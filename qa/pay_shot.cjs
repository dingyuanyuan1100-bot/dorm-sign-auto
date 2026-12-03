// 离线渲染支付页：CDP 注入 token + 拦截全部 API 请求返回 mock，不接触任何线上服务
// 用法：node pay_shot.cjs [输出目录]
const { spawn } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");
const zlib = require("zlib");

const CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const PORT = 9441;
const WEB_PORT = Number(process.env.QA_PORT || 5275);
const BASE = "http://127.0.0.1:" + WEB_PORT;
const W = 390,
  H = Number(process.env.QA_H || 867),
  DPR = 2;
const outDir = process.argv[2] || path.join(__dirname, "pay");

/* ---------- PNG ---------- */
function decode(buf) {
  let p = 8,
    width = 0,
    height = 0,
    ct = 6;
  const idat = [];
  while (p < buf.length) {
    const len = buf.readUInt32BE(p);
    const type = buf.toString("ascii", p + 4, p + 8);
    const d = buf.subarray(p + 8, p + 8 + len);
    if (type === "IHDR") {
      width = d.readUInt32BE(0);
      height = d.readUInt32BE(4);
      ct = d[9];
    } else if (type === "IDAT") idat.push(d);
    else if (type === "IEND") break;
    p += 12 + len;
  }
  const ch = ct === 6 ? 4 : 3;
  const raw = zlib.inflateSync(Buffer.concat(idat));
  const stride = width * ch;
  const out = Buffer.alloc(width * height * ch);
  let pos = 0;
  for (let y = 0; y < height; y++) {
    const f = raw[pos++];
    const line = raw.subarray(pos, pos + stride);
    pos += stride;
    const base = y * stride;
    if (f === 0) line.copy(out, base);
    else if (f === 2) {
      for (let i = 0; i < stride; i++)
        out[base + i] = (line[i] + (i >= ch ? out[base + i - ch] : 0)) & 0xff;
    } else if (f === 1) {
      for (let i = 0; i < stride; i++)
        out[base + i] = (line[i] + (i >= ch ? out[base + i - ch] : 0)) & 0xff;
    } else if (f === 3) {
      for (let i = 0; i < stride; i++) {
        const a = i >= ch ? out[base + i - ch] : 0;
        const b = y > 0 ? out[base - stride + i] : 0;
        out[base + i] = (line[i] + ((a + b) >> 1)) & 0xff;
      }
    } else {
      for (let i = 0; i < stride; i++) {
        const a = i >= ch ? out[base + i - ch] : 0;
        const b = y > 0 ? out[base - stride + i] : 0;
        const c = i >= ch && y > 0 ? out[base - stride + i - ch] : 0;
        const pa = Math.abs(b - c),
          pb = Math.abs(a - c),
          pc = Math.abs(a + b - 2 * c);
        const pr = pa <= pb && pa <= pc ? a : pb <= pc ? b : c;
        out[base + i] = (line[i] + pr) & 0xff;
      }
    }
  }
  return { width, height, ch, data: out };
}

function chunk(type, data) {
  const len = Buffer.alloc(4);
  len.writeUInt32BE(data.length, 0);
  const td = Buffer.concat([Buffer.from(type, "ascii"), data]);
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(zlib.crc32(td) >>> 0, 0);
  return Buffer.concat([len, td, crc]);
}

function encodeRGB(w, h, data) {
  const stride = w * 3;
  const raw = Buffer.alloc((stride + 1) * h);
  for (let y = 0; y < h; y++) {
    raw[y * (stride + 1)] = 0;
    data.copy
      ? data.copy(raw, y * (stride + 1) + 1, y * stride, y * stride + stride)
      : Buffer.from(data).copy(raw, y * (stride + 1) + 1, y * stride, y * stride + stride);
  }
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(w, 0);
  ihdr.writeUInt32BE(h, 4);
  ihdr[8] = 8;
  ihdr[9] = 2;
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk("IHDR", ihdr),
    chunk("IDAT", zlib.deflateSync(raw, { level: 9 })),
    chunk("IEND", Buffer.alloc(0)),
  ]);
}

function cropTo(img, w, h) {
  const out = Buffer.alloc(w * h * 3);
  const cw = Math.min(w, img.width),
    chh = Math.min(h, img.height);
  for (let y = 0; y < chh; y++) {
    for (let x = 0; x < cw; x++) {
      const s = (y * img.width + x) * img.ch;
      const d = (y * w + x) * 3;
      out[d] = img.data[s];
      out[d + 1] = img.data[s + 1];
      out[d + 2] = img.data[s + 2];
    }
  }
  return out;
}

/* ---------- mock ---------- */
const MOCK = {
  "/api/auth/me": { username: "20230001", has_dorm_account: true, student_id: "20230001" },
  "/api/dorm-account": { student_id: "20230001", nickname: "同学", bound: true },
  "/api/locations": [],
  "/api/schedules": [],
  "/api/logs": [],
  "/api/logs/stats": { ok_total: 86 },
  "/api/pay/membership": { active: true, expire_at: "2027-01-03 23:59:59", days_left: 30 },
  "/api/pay/plans": [
    { code: "month", name: "包月", months: 1, price: "2.00" },
    { code: "year", name: "包年", months: 12, price: "22.00", orig_price: "24.00", badge: "推荐" },
  ],
  "/api/pay/orders": [
    {
      out_trade_no: "DS202612041030120001",
      name: "晚寝通包年",
      money: "22.00",
      status: 1,
      created_at: "2026-12-04 10:30:12",
      paid_at: "2026-12-04 10:31:05",
      end_at: "2027-01-03 23:59:59",
    },
    {
      out_trade_no: "DS202611050912330002",
      name: "晚寝通包月",
      money: "2.00",
      status: 1,
      created_at: "2026-11-05 09:12:33",
      paid_at: "2026-11-05 09:13:01",
      end_at: "2026-12-04 23:59:59",
    },
  ],
};

// 运行期覆盖层：脚本可以在中途替换某条接口的返回，用来验证支付形态分支
const MUT = {};

function bodyFor(url) {
  const u = new URL(url);
  const p = u.pathname.replace(/\/+$/, "");
  if (p in MUT) return MUT[p];
  for (const k of Object.keys(MOCK)) {
    if (p === k) return MOCK[k];
  }
  return {};
}

/* ---------- CDP ---------- */
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const getJSON = async (url) => (await fetch(url)).json();

async function main() {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "dormpay-"));
  const chrome = spawn(
    CHROME,
    [
      "--headless=new",
      "--disable-gpu",
      "--hide-scrollbars",
      "--no-first-run",
      "--no-default-browser-check",
      "--no-proxy-server",
      "--force-device-scale-factor=" + DPR,
      "--remote-debugging-port=" + PORT,
      "--user-data-dir=" + profile,
      "about:blank",
    ],
    { stdio: "ignore" },
  );

  let ver = null;
  for (let i = 0; i < 60; i++) {
    try {
      ver = await getJSON("http://127.0.0.1:" + PORT + "/json/version");
      if (ver) break;
    } catch {}
    await sleep(200);
  }
  if (!ver) throw new Error("Chrome 未启动");

  const targets = await getJSON("http://127.0.0.1:" + PORT + "/json/list");
  const page = targets.find((t) => t.type === "page");
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((res, rej) => {
    ws.onopen = res;
    ws.onerror = rej;
  });

  let id = 0;
  const pending = new Map();
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.id && pending.has(msg.id)) {
      const { res, rej } = pending.get(msg.id);
      pending.delete(msg.id);
      msg.error ? rej(new Error(JSON.stringify(msg.error))) : res(msg.result);
      return;
    }
    if (msg.method === "Fetch.requestPaused") {
      const { requestId, request } = msg.params;
      const url = request.url;
      if (/\/api\//.test(url)) {
        const payload = JSON.stringify({ success: true, data: bodyFor(url) });
        send("Fetch.fulfillRequest", {
          requestId,
          responseCode: 200,
          responseHeaders: [
            { name: "Content-Type", value: "application/json; charset=utf-8" },
            { name: "Access-Control-Allow-Origin", value: "*" },
            { name: "Access-Control-Allow-Headers", value: "*" },
            { name: "Access-Control-Allow-Methods", value: "*" },
          ],
          body: Buffer.from(payload).toString("base64"),
        }).catch(() => {});
      } else {
        send("Fetch.continueRequest", { requestId }).catch(() => {});
      }
    }
  };
  const send = (method, params = {}) =>
    new Promise((res, rej) => {
      const mid = ++id;
      pending.set(mid, { res, rej });
      ws.send(JSON.stringify({ id: mid, method, params }));
    });

  await send("Page.enable");
  await send("Runtime.enable");
  await send("Fetch.enable", {
    patterns: [{ urlPattern: "*", requestStage: "Request" }],
  });
  await send("Emulation.setDeviceMetricsOverride", {
    width: W,
    height: H,
    deviceScaleFactor: DPR,
    mobile: true,
  });

  // Safari-like：先访问 shell 写 token
  await send("Page.navigate", { url: BASE + "/?flat=1" });
  await sleep(900);
  await send("Runtime.evaluate", {
    expression: "localStorage.setItem('dorm.token','qa-mock-token');'ok'",
  });

  fs.mkdirSync(outDir, { recursive: true });
  const shot = async (name) => {
    const r = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
    fs.writeFileSync(path.join(outDir, name + ".png"), Buffer.from(r.data, "base64"));
    console.log("saved", name + ".png");
  };
  const evalJS = async (expr) => {
    const r = await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
    return r.result?.value;
  };

  await send("Page.navigate", { url: BASE + "/?flat=1&r=me#me" });
  await sleep(2600);
  await shot("me");

  // 滚到中间：确认头部（标题/账户卡/两个入口）原地不动，只有列表滚动
  const midScroll = await evalJS(`(() => {
    const el = document.querySelector('.mebody');
    if (!el) return 'no-body';
    el.scrollTop = 70;
    return el.scrollTop;
  })()`);
  console.log("me mid scroll:", midScroll);
  await sleep(400);
  await shot("me-scroll");

  // 滚到底：确认退出登录完整露出且不被底部导航压住
  await evalJS(`(() => { const el = document.querySelector('.mebody'); if (el) el.scrollTop = el.scrollHeight; return 'ok'; })()`);
  await sleep(400);
  await shot("me-bottom");
  await evalJS(`(() => { const el = document.querySelector('.mebody'); if (el) el.scrollTop = 0; return 'ok'; })()`);
  await sleep(300);

  // 学习通：暂未开放，只给一个 toast
  const study = await evalJS(`(() => {
    const b = document.querySelector('.bookcard[data-k="study"]');
    if (!b) return 'no-study';
    b.click();
    return 'clicked';
  })()`);
  console.log("tap study:", study);
  await sleep(500);
  await shot("me-toast");

  const opened = await evalJS(`(() => {
    const b = document.querySelector('.listrow[data-key="sub"] .listrow__value');
    if (!b) return 'no-row';
    b.click();
    return 'clicked';
  })()`);
  console.log("open pay:", opened);
  await sleep(1400);
  await shot("orders");

  // 订单详情：点第一条订单
  const od = await evalJS(`(() => {
    const b = document.querySelector('.ordrow');
    if (!b) return 'no-order';
    b.click();
    return 'ok';
  })()`);
  console.log("open order detail:", od);
  await sleep(600);
  await shot("orders-detail");
  await evalJS(`(() => { document.querySelector('.orddet__ok')?.click(); return 'ok'; })()`);
  await sleep(400);
  await evalJS(`(() => {
    const b = document.querySelector('.ordpage__back');
    if (b) b.click();
    return 'ok';
  })()`);
  await sleep(500);

  const opened2 = await evalJS(`(() => {
    const b = document.querySelector('.bookcard[data-k="night"]');
    if (!b) return 'no-night';
    b.click();
    return 'clicked';
  })()`);
  console.log("open pay:", opened2);
  await sleep(1400);
  await shot("pay");

  // 选中包年再截一张
  const picked = await evalJS(`(() => {
    const h = document.querySelectorAll('.planhit');
    if (!h.length) return 'no-plan';
    h[1].click();
    return 'ok';
  })()`);
  console.log("pick year:", picked);
  await sleep(600);
  await shot("pay-year");

  // 回到包月，点「确认支付」截渠道弹层
  await evalJS(`(() => { document.querySelectorAll('.planhit')[0].click(); return 'ok'; })()`);
  await sleep(300);
  const sheet = await evalJS(`(() => {
    const b = document.querySelector('.paypage__cta');
    if (!b) return 'no-cta';
    b.click();
    return 'ok';
  })()`);
  console.log("open sheet:", sheet);
  await sleep(700);
  await shot("pay-sheet");

  // 打印关键元素的实际盒子，核对是否与画布坐标一致
  const boxes = await evalJS(`(() => {
    const pick = (s) => { const e = document.querySelector(s); if (!e) return null;
      const r = e.getBoundingClientRect(); return [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)]; };
    return JSON.stringify({
      page: pick('.paypage'), stairs: pick('.paypage__stairs'), dog: pick('.paypage__dog'),
      title: pick('.paypage__title'), plans: pick('.plans'), svc: pick('.svc'),
      note: pick('.paypage__note'), cta: pick('.paypage__cta'), terms: pick('.paypage__terms'),
      vw: innerWidth, vh: innerHeight, dpr: devicePixelRatio,
    });
  })()`);
  console.log("boxes", boxes);

  // 先把支付页关掉，否则意见反馈会被压在下面
  await evalJS(`(() => { document.querySelector('.paypage__back')?.click(); return 'ok'; })()`);
  await sleep(700);

  // 意见反馈：表单页应有返回按钮；详情里看图时返回先退看图
  await evalJS(`(() => {
    const b = document.querySelector('.listrow[data-key="feedback"] .listrow__value');
    if (b) b.click();
    return 'ok';
  })()`);
  await sleep(900);
  await shot("fb-form");
  const fbBack = await evalJS(`(async () => {
    const b = document.querySelector('.fb__back');
    if (!b) return 'no-back';
    b.click();
    await new Promise(r => setTimeout(r, 500));
    return document.querySelector('.fb') ? 'still-open' : 'closed';
  })()`);
  console.log("fb back:", fbBack);

  /* ---------- 支付形态分支：二维码兜底 / scheme 直唤 ---------- */
  const openPay = async () => {
    await evalJS(`(() => { document.querySelector('.bookcard[data-k="night"]')?.click(); return 'ok'; })()`);
    await sleep(1200);
    await evalJS(`(() => { document.querySelector('.paypage__cta')?.click(); return 'ok'; })()`);
    await sleep(600);
  };
  const closePay = async () => {
    await evalJS(`(() => { document.querySelector('.sheet__btn')?.click(); return 'ok'; })()`);
    await sleep(400);
    await evalJS(`(() => { document.querySelector('.paypage__back')?.click(); return 'ok'; })()`);
    await sleep(600);
  };
  const baseOrder = {
    out_trade_no: "DS202612040100000001",
    trade_no: "T2026120400001",
    plan: "month",
    name: "晚寝通包月",
    money: "2.00",
    status: 0,
    created_at: "2026-12-04 01:00:00",
    paid_at: null,
    end_at: null,
  };

  // 1) 平台只给二维码内容（weixin://wxpay/bizpayurl…）：应用内出二维码
  MUT["/api/pay/create"] = {
    ...baseOrder,
    pay_type: "wxpay",
    pay_kind: "qrcode",
    pay_url: "weixin://wxpay/bizpayurl?pr=qaMock01",
  };
  await openPay();
  await evalJS(`(() => { document.querySelectorAll('.paychan__item')[0]?.click(); return 'ok'; })()`);
  await sleep(1200);
  await shot("pay-qr");
  console.log(
    "qr:",
    await evalJS(`(() => {
      const svg = document.querySelector('.payqr svg');
      const r = svg ? svg.getBoundingClientRect() : null;
      return JSON.stringify({
        hasQr: !!svg,
        size: r ? [Math.round(r.width), Math.round(r.height)] : null,
        title: document.querySelector('.sheet__title')?.textContent || '',
        reload: !!document.querySelector('.sheet__actions .sheet__btn:only-child'),
      });
    })()`),
  );
  await closePay();

  // 2) 平台给 scheme（alipays://…）：直接唤起支付宝，页面不能被导航走
  MUT["/api/pay/create"] = {
    ...baseOrder,
    pay_type: "alipay",
    pay_kind: "scheme",
    pay_url: "alipays://platformapi/startapp?appId=20000067&url=https%3A%2F%2Fqr.alipay.com%2FqaMock",
  };
  await openPay();
  await evalJS(`(() => { document.querySelectorAll('.paychan__item')[1]?.click(); return 'ok'; })()`);
  await sleep(1200);
  await shot("pay-scheme");
  console.log(
    "scheme:",
    await evalJS(`(() => JSON.stringify({
      title: document.querySelector('.sheet__title')?.textContent || '',
      alive: !!document.querySelector('.paypage'),
      href: location.href.slice(0, 24),
    }))()`),
  );
  await closePay();

  // 3) jump（默认形态）：仍是「已打开支付页面」，行为与改造前一致
  MUT["/api/pay/create"] = {
    ...baseOrder,
    pay_type: "wxpay",
    pay_kind: "jump",
    pay_url: "https://pay.example.com/submit.php?out_trade_no=DS202612040100000001",
  };
  await openPay();
  await evalJS(`(() => { document.querySelectorAll('.paychan__item')[0]?.click(); return 'ok'; })()`);
  await sleep(1200);
  await shot("pay-jump");
  console.log(
    "jump:",
    await evalJS(`(() => JSON.stringify({
      title: document.querySelector('.sheet__title')?.textContent || '',
      hasReopen: [...document.querySelectorAll('.sheet__btn')].some(b => /重新打开|再次唤起/.test(b.textContent)),
    }))()`),
  );

  ws.close();
  chrome.kill();
  try {
    fs.rmSync(profile, { recursive: true, force: true });
  } catch {}
}

main().catch((e) => {
  console.error("FAIL", e.message);
  process.exit(1);
});
