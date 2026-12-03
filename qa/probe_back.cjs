// 诊断：订阅管理 / 支付页 / 意见反馈 的返回按钮是否可点、是否被遮挡
// 用法：node qa/probe_back.cjs
const { spawn } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const PORT = 9442;
const WEB_PORT = Number(process.env.QA_PORT || 5275);
const BASE = "http://127.0.0.1:" + WEB_PORT;
const W = 390,
  H = 867,
  DPR = 2;

const MOCK = {
  "/api/auth/me": { username: "20230001", has_dorm_account: true, student_id: "20230001" },
  "/api/dorm-account": { student_id: "20230001", nickname: "同学", bound: true },
  "/api/locations": [],
  "/api/schedules": [],
  "/api/logs": [],
  "/api/pay/membership": { active: true, expire_at: "2027-01-03 23:59:59", days_left: 30 },
  "/api/pay/plans": [
    { code: "month", name: "包月", months: 1, price: "2.00" },
    { code: "year", name: "包年", months: 12, price: "22.00", orig_price: "24.00", badge: "推荐" },
  ],
  "/api/pay/orders": [],
};
function bodyFor(url) {
  const u = new URL(url);
  const p = u.pathname.replace(/\/+$/, "");
  for (const k of Object.keys(MOCK)) if (p === k) return MOCK[k];
  return {};
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const getJSON = async (url) => (await fetch(url)).json();

async function main() {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "dormprobe-"));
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
  const send = (method, params = {}) =>
    new Promise((res, rej) => {
      const mid = ++id;
      pending.set(mid, { res, rej });
      ws.send(JSON.stringify({ id: mid, method, params }));
    });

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
      if (/\/api\//.test(request.url)) {
        const payload = JSON.stringify({ success: true, data: bodyFor(request.url) });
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

  await send("Page.enable");
  await send("Runtime.enable");
  await send("Fetch.enable", { patterns: [{ urlPattern: "*", requestStage: "Request" }] });
  await send("Emulation.setDeviceMetricsOverride", { width: W, height: H, deviceScaleFactor: DPR, mobile: true });

  await send("Page.navigate", { url: BASE + "/?flat=1" });
  await sleep(900);
  await send("Runtime.evaluate", { expression: "localStorage.setItem('dorm.token','qa-mock-token');'ok'" });

  const evalJS = async (expr) => {
    const r = await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) return "EXC: " + (r.exceptionDetails.exception?.description || r.exceptionDetails.text);
    return r.result?.value;
  };

  const probe = (sel) => `(() => {
    const el = document.querySelector(${JSON.stringify(sel)});
    if (!el) return { found: false };
    const r = el.getBoundingClientRect();
    const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
    const hit = document.elementFromPoint(cx, cy);
    const cls = (n) => (n && n.className) ? (typeof n.className === 'string' ? n.className : n.tagName) : (n ? n.tagName : null);
    return {
      found: true,
      rect: [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)],
      hit: cls(hit),
      ok: hit ? el.contains(hit) : false,
      pe: getComputedStyle(el).pointerEvents,
      vis: getComputedStyle(el).visibility,
      op: getComputedStyle(el).opacity,
    };
  })()`;

  await send("Page.navigate", { url: BASE + "/?flat=1&r=me#me" });
  await sleep(2600);

  console.log("=== 我的页：订阅管理右侧值 ===");
  console.log(
    await evalJS(`(() => {
    const b = document.querySelector('.listrow[data-key="sub"] .listrow__value');
    if (!b) return 'no-row';
    const r = b.getBoundingClientRect();
    return { text: b.textContent, rect: [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)] };
  })()`),
  );

  await evalJS(`document.querySelector('.listrow[data-key="sub"] .listrow__value').click()`);
  await sleep(900);
  console.log("=== 订阅管理 ===");
  console.log("ordpage:", await evalJS(`!!document.querySelector('.ordpage')`));
  console.log("back:", JSON.stringify(await evalJS(probe(".ordpage__back"))));
  await evalJS(`document.querySelector('.ordpage__back')?.click()`);
  await sleep(700);
  console.log("after back → ordpage:", await evalJS(`!!document.querySelector('.ordpage')`));

  await evalJS(`document.querySelector('.listrow[data-key="sub"] .listrow__value').click()`);
  await sleep(700);
  await evalJS(`document.querySelector('.ordcard__cta')?.click()`);
  await sleep(900);
  console.log("=== 支付页 ===");
  console.log("paypage:", await evalJS(`!!document.querySelector('.paypage')`));
  console.log("back:", JSON.stringify(await evalJS(probe(".paypage__back"))));
  await evalJS(`document.querySelector('.paypage__back')?.click()`);
  await sleep(700);
  console.log(
    "after pay back → paypage:",
    await evalJS(`!!document.querySelector('.paypage')`),
    "| ordpage:",
    await evalJS(`!!document.querySelector('.ordpage')`),
    "| hash:",
    await evalJS(`location.hash`),
  );

  await evalJS(`document.querySelector('.listrow[data-key="feedback"] .listrow__value')?.click()`);
  await sleep(900);
  console.log("=== 意见反馈 ===");
  console.log("fb:", await evalJS(`!!document.querySelector('.fb')`), "step:", await evalJS(`document.querySelector('.fb')?.dataset.step`));
  console.log("fb__back:", await evalJS(`!!document.querySelector('.fb__back')`));
  console.log("fb buttons:", await evalJS(`Array.from(document.querySelectorAll('.fb button')).map(b => b.className)`));

  console.log("-- 模拟安卓返回键 --");
  console.log("ret:", await evalJS(`(() => { const f = window.__dormBack; return f ? String(f()) : 'no-hook'; })()`));
  await sleep(600);
  console.log("after → fb:", await evalJS(`!!document.querySelector('.fb')`));

  ws.close();
  chrome.kill();
  try {
    fs.rmSync(profile, { recursive: true, force: true });
  } catch {}
}

main().catch((e) => {
  console.error("ERR", e);
  process.exit(1);
});
