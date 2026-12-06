// 数值验证三处「局部滚动」：位置库 / 订阅管理 / 新建任务弹层
// 用法：node qa/probe_sticky.cjs   （不联网、不发支付请求，全部 API 走本地 mock）
const { spawn } = require("child_process");
const http = require("http");
const fs = require("fs");
const path = require("path");

const CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const PORT = 9447;
const WEB = 5288;
const DIST = path.join(__dirname, "..", "dorm-app", "dist");

const MIME = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".woff2": "font/woff2", ".webp": "image/webp", ".png": "image/png", ".svg": "image/svg+xml", ".json": "application/json" };

function serve() {
  return new Promise((res) => {
    const s = http.createServer((req, rp) => {
      let p = decodeURIComponent(req.url.split("?")[0]);
      if (p === "/") p = "/index.html";
      let f = path.join(DIST, p);
      if (!fs.existsSync(f) || fs.statSync(f).isDirectory()) f = path.join(DIST, "index.html");
      rp.writeHead(200, { "Content-Type": MIME[path.extname(f)] || "application/octet-stream" });
      fs.createReadStream(f).pipe(rp);
    });
    s.listen(WEB, "127.0.0.1", () => res(s));
  });
}

const LOCS = Array.from({ length: 9 }, (_, i) => ({
  id: i + 1,
  name: "晚寝任务位置" + (i + 1),
  lat: "31.677381",
  lng: "118.555756",
  is_default: i === 0,
}));

const ORDERS = Array.from({ length: 12 }, (_, i) => ({
  out_trade_no: "QA" + i,
  name: "晚寝提醒 · 包月",
  money: "2.00",
  status: i === 0 ? 0 : i === 6 ? 1 : 2,
  created_at: "2026-12-0" + ((i % 6) + 1) + " 12:00:00",
  plan: "month",
  days: 30,
}));

const SCHEDULES = Array.from({ length: 6 }, (_, i) => ({
  id: i + 1,
  sign_time: "22:0" + i,
  remark: "",
  mode: "daily",
  location_id: 1,
  enabled: true,
}));

function mockFor(url) {
  const u = new URL(url);
  const p = u.pathname;
  if (p === "/api/auth/me") return { id: 1, username: "qa", nickname: "QA" };
  if (p === "/api/dorm-account") return { bound: false };
  if (p === "/api/locations") return LOCS;
  if (p === "/api/schedules") return SCHEDULES;
  if (p === "/api/logs/stats") return { total: 128, ok: 128, month_ok: 22, days: 30 };
  if (p === "/api/logs") return Array.from({ length: 20 }, (_, i) => ({ id: i + 1, ok: 1, run_at: "2026-12-0" + ((i % 6) + 1) + " 22:00:00", schedule_id: 1 }));
  if (p === "/api/pay/membership") return { active: true, expire_at: "2027-02-03 00:00:00", days_left: 59 };
  if (p === "/api/pay/orders") return ORDERS;
  if (p === "/api/pay/plans") return [{ id: "month", name: "包月", price: 2, origin: 2 }, { id: "year", name: "包年", price: 22, origin: 24 }];
  if (p === "/api/feedback") return [];
  return {};
}

let id = 0;
const send = (ws, method, params) =>
  new Promise((res, rej) => {
    const i = ++id;
    const on = (m) => {
      const d = JSON.parse(m.data);
      if (d.id === i) {
        ws.removeEventListener("message", on);
        d.error ? rej(new Error(method + ": " + d.error.message)) : res(d.result);
      }
    };
    ws.addEventListener("message", on);
    ws.send(JSON.stringify({ id: i, method, params }));
  });

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function main() {
  const server = await serve();
  const profile = path.join(require("os").tmpdir(), "qa-sticky-" + Date.now());
  const chrome = spawn(CHROME, [
    "--headless=new",
    "--remote-debugging-port=" + PORT,
    "--user-data-dir=" + profile,
    "--no-first-run",
    "--no-default-browser-check",
    "--window-size=500,900",
    "about:blank",
  ]);

  let target = null;
  for (let i = 0; i < 60; i++) {
    try {
      const r = await fetch(`http://127.0.0.1:${PORT}/json/list`);
      const list = await r.json();
      target = list.find((t) => t.type === "page");
      if (target) break;
    } catch {}
    await sleep(200);
  }
  if (!target) throw new Error("chrome 未就绪");

  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((r) => ws.addEventListener("open", r, { once: true }));

  await send(ws, "Page.enable");
  await send(ws, "Runtime.enable");
  await send(ws, "Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
  await send(ws, "Fetch.enable", { patterns: [{ urlPattern: "*" }] });

  ws.addEventListener("message", async (m) => {
    const d = JSON.parse(m.data);
    if (d.method !== "Fetch.requestPaused") return;
    const { requestId, request } = d.params;
    if (request.url.includes("/api/")) {
      const cors = [
        { name: "Access-Control-Allow-Origin", value: "*" },
        { name: "Access-Control-Allow-Headers", value: "*" },
        { name: "Access-Control-Allow-Methods", value: "GET,POST,PUT,DELETE,OPTIONS" },
        { name: "Access-Control-Max-Age", value: "600" },
      ];
      if (request.method === "OPTIONS") {
        send(ws, "Fetch.fulfillRequest", { requestId, responseCode: 204, responseHeaders: cors }).catch(() => {});
        return;
      }
      const body = Buffer.from(JSON.stringify({ success: true, data: mockFor(request.url) })).toString("base64");
      send(ws, "Fetch.fulfillRequest", {
        requestId,
        responseCode: 200,
        responseHeaders: [{ name: "Content-Type", value: "application/json" }, ...cors],
        body,
      }).catch(() => {});
    } else {
      send(ws, "Fetch.continueRequest", { requestId }).catch(() => {});
    }
  });

  const TOKEN = "qa.mock.token";
  await send(ws, "Page.addScriptToEvaluateOnNewDocument", {
    source: `try{localStorage.setItem('dorm.token','${TOKEN}');localStorage.setItem('dorm.notice.seen','20261206a');}catch(e){}`,
  });

  ws.addEventListener("message", (m) => {
    const d = JSON.parse(m.data);
    if (d.method === "Runtime.exceptionThrown") {
      const t = d.params.exceptionDetails;
      console.log("JS_ERROR", (t.exception && (t.exception.description || t.exception.value)) || t.text);
    }
    if (d.method === "Runtime.consoleAPICalled" && d.params.type === "error") {
      console.log("CONSOLE_ERROR", d.params.args.map((a) => a.value || a.description).join(" ").slice(0, 200));
    }
  });

  const results = [];
  const check = (name, ok, extra = "") => {
    results.push({ name, ok });
    console.log((ok ? "PASS " : "FAIL ") + name + (extra ? "  " + extra : ""));
  };

  const go = async (hash) => {
    await send(ws, "Page.navigate", { url: `http://127.0.0.1:${WEB}/#${hash}` });
    await sleep(1200);
    for (let i = 0; i < 40; i++) {
      const ok = await evalJs(`!!document.querySelector('.mepage, .locpage, .taskpage, [class*=page]') && !document.querySelector('.splash')`);
      if (ok) return;
      await sleep(200);
    }
  };

  const evalJs = async (expr) => {
    const r = await send(ws, "Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true });
    return r.result.value;
  };

  // ---------- 1. 位置库 ----------
  await go("locations");
  let m = await evalJs(`(() => {
    const sc = document.querySelector('.locpage__scroll');
    if (!sc) return { err: 'no scroll' };
    const map = document.querySelector('.map').getBoundingClientRect();
    const title = document.querySelector('.page-title').getBoundingClientRect();
    return { mapTop: map.top, titleTop: title.top, sh: sc.scrollHeight, ch: sc.clientHeight, st: sc.scrollTop };
  })()`);
  check("位置库：存在独立滚动区", !m.err, JSON.stringify(m));
  check("位置库：列表可滚动（内容高于视口）", m.sh > m.ch + 20, `scrollH=${m.sh} clientH=${m.ch}`);

  const before = m;
  await evalJs(`(() => { const sc = document.querySelector('.locpage__scroll'); sc.scrollTop = 260; return sc.scrollTop; })()`);
  await sleep(260);
  let after = await evalJs(`(() => {
    const sc = document.querySelector('.locpage__scroll');
    const map = document.querySelector('.map').getBoundingClientRect();
    const title = document.querySelector('.page-title').getBoundingClientRect();
    return { mapTop: map.top, titleTop: title.top, st: sc.scrollTop };
  })()`);
  check("位置库：列表确实滚动", after.st > 100, "scrollTop=" + after.st);
  check("位置库：地图固定不动", Math.abs(after.mapTop - before.mapTop) < 0.5, `${before.mapTop} → ${after.mapTop}`);
  check("位置库：标题固定不动", Math.abs(after.titleTop - before.titleTop) < 0.5);

  // ---------- 2. 订阅管理 ----------
  await go("me");
  const clicked = await evalJs(`(() => {
    const b = document.querySelector('.listrow[data-key="sub"] .listrow__value');
    if (!b) return 'none';
    b.click(); return 'clicked';
  })()`);
  await sleep(1400);

  let o = await evalJs(`(() => {
    const sc = document.querySelector('.ordpage__scroll');
    const card = document.querySelector('.ordcard');
    if (!sc || !card) return { err: 'no ordpage' };
    const r = card.getBoundingClientRect();
    return { cardTop: r.top, sh: sc.scrollHeight, ch: sc.clientHeight, st: sc.scrollTop };
  })()`);
  check("订阅管理：订单区独立滚动", !o.err, JSON.stringify(o));
  check("订阅管理：列表可滚动", o.sh > o.ch + 20, `scrollH=${o.sh} clientH=${o.ch}`);

  await evalJs(`(() => { const sc = document.querySelector('.ordpage__scroll'); sc.scrollTop = 240; return sc.scrollTop; })()`);
  await sleep(240);
  let o2 = await evalJs(`(() => {
    const sc = document.querySelector('.ordpage__scroll');
    const card = document.querySelector('.ordcard').getBoundingClientRect();
    return { cardTop: card.top, st: sc.scrollTop };
  })()`);
  check("订阅管理：列表确实滚动", o2.st > 80, "scrollTop=" + o2.st);
  check("订阅管理：服务状态卡固定", Math.abs(o2.cardTop - o.cardTop) < 0.5, `${o.cardTop} → ${o2.cardTop}`);

  // ---------- 3. 新建任务弹层 ----------
  await go("tasks");
  await evalJs(`(() => {
    const b = [...document.querySelectorAll('button')].find(e => (e.textContent||'').includes('新建签到任务'));
    if (b) { b.click(); return 'clicked'; } return 'none';
  })()`);
  await sleep(900);

  let s = await evalJs(`(() => {
    const body = document.querySelector('.sheet__body');
    const wheel = document.querySelector('.sheet__body') ? document.querySelector('.sheet').querySelector('.sheet__fields') : null;
    const sheet = document.querySelector('.sheet');
    if (!sheet) return { err: 'no sheet' };
    const w = sheet.querySelector('.sheet__fields');
    return {
      hasBody: !!body,
      sh: body ? body.scrollHeight : 0,
      ch: body ? body.clientHeight : 0,
      wheelTop: w ? w.getBoundingClientRect().top : null,
      sheetH: sheet.getBoundingClientRect().height,
    };
  })()`);
  check("新建任务：存在固定区 + 滚动区", s.hasBody, JSON.stringify(s));
  check("新建任务：位置列表可滚动", s.sh > s.ch + 10, `scrollH=${s.sh} clientH=${s.ch}`);

  await evalJs(`(() => { const b = document.querySelector('.sheet__body'); b.scrollTop = 200; return b.scrollTop; })()`);
  await sleep(240);
  let s2 = await evalJs(`(() => {
    const body = document.querySelector('.sheet__body');
    const sheet = document.querySelector('.sheet');
    const w = sheet.querySelector('.sheet__fields').getBoundingClientRect();
    return { st: body.scrollTop, wheelTop: w.top };
  })()`);
  check("新建任务：列表确实滚动", s2.st > 60, "scrollTop=" + s2.st);
  check("新建任务：时间/备注区固定", Math.abs(s2.wheelTop - s.wheelTop) < 0.5, `${s.wheelTop} → ${s2.wheelTop}`);

  const fails = results.filter((r) => !r.ok).length;
  console.log(`\n${fails ? "HAS_FAILURE" : "ALL_PASS"} ${results.length - fails}/${results.length}`);

  ws.close();
  chrome.kill();
  server.close();
  process.exit(fails ? 1 : 0);
}

main().catch((e) => {
  console.error("ERR", e.message);
  process.exit(1);
});
