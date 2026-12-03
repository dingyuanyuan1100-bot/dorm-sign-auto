// 页面过渡探针：订阅管理 / 意见反馈 的入场动画、退出动画与是否真的卸载
const { spawn } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const PORT = 9469;
const BASE = "http://127.0.0.1:5275";
const W = 390, H = 867, DPR = 2;

const MOCK = {
  "/api/auth/me": { username: "20230001", has_dorm_account: true, student_id: "20230001" },
  "/api/dorm-account": { student_id: "20230001", nickname: "同学", bound: true },
  "/api/locations": [],
  "/api/schedules": [],
  "/api/logs": [],
  "/api/logs/stats": { ok_total: 86 },
  "/api/pay/membership": { active: true, expire_at: "2027-01-03 23:59:59", days_left: 30 },
  "/api/pay/plans": [{ code: "month", months: 1, price: "2.00" }, { code: "year", months: 12, price: "22.00", orig_price: "24.00" }],
  "/api/pay/orders": [
    { out_trade_no: "DS202612040001", name: "晚寝通 · 包月", money: "2.00", status: 1, created_at: "2026-12-03 23:58:00", end_at: "2027-01-03 23:59:59" },
    { out_trade_no: "DS202611010002", name: "晚寝通 · 包年", money: "22.00", status: 2, created_at: "2026-11-01 20:11:00" },
  ],
  "/api/feedback/mine": [],
};
function bodyFor(url) {
  const p = new URL(url).pathname.replace(/\/+$/, "");
  for (const k of Object.keys(MOCK)) if (p === k) return MOCK[k];
  return {};
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const getJSON = async (u) => (await fetch(u)).json();

async function main() {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "dormprobe-nav-"));
  const chrome = spawn(CHROME, [
    "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-proxy-server",
    "--force-device-scale-factor=" + DPR, "--remote-debugging-port=" + PORT,
    "--user-data-dir=" + profile, "about:blank",
  ], { stdio: "ignore" });
  for (let i = 0; i < 60; i++) {
    try { if (await getJSON("http://127.0.0.1:" + PORT + "/json/version")) break; } catch {}
    await sleep(200);
  }
  const list = await getJSON("http://127.0.0.1:" + PORT + "/json/list");
  const page = list.find((t) => t.type === "page");
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  let id = 0;
  const pending = new Map();
  const send = (m, p = {}) => new Promise((res, rej) => {
    const mid = ++id;
    pending.set(mid, { res, rej });
    ws.send(JSON.stringify({ id: mid, method: m, params: p }));
  });
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (!msg.id || !pending.has(msg.id)) return;
    const { res, rej } = pending.get(msg.id);
    pending.delete(msg.id);
    msg.error ? rej(new Error(msg.error.message)) : res(msg.result);
  };

  await send("Fetch.enable", { patterns: [{ urlPattern: "*", requestStage: "Request" }] });
  ws.addEventListener("message", async (ev) => {
    const m = JSON.parse(ev.data);
    if (m.method !== "Fetch.requestPaused") return;
    const { requestId, request } = m.params;
    if (!/\/api\//.test(request.url)) return send("Fetch.continueRequest", { requestId }).catch(() => {});
    await send("Fetch.fulfillRequest", {
      requestId, responseCode: 200,
      responseHeaders: [
        { name: "Content-Type", value: "application/json; charset=utf-8" },
        { name: "Access-Control-Allow-Origin", value: "*" },
        { name: "Access-Control-Allow-Headers", value: "*" },
        { name: "Access-Control-Allow-Methods", value: "GET,POST,PUT,DELETE,OPTIONS" },
      ],
      body: Buffer.from(JSON.stringify({ success: true, data: bodyFor(request.url) })).toString("base64"),
    }).catch(() => {});
  });

  const ev = async (expr) => (await send("Runtime.evaluate", { expression: expr, returnByValue: true })).result.value;

  await send("Emulation.setDeviceMetricsOverride", { width: W, height: H, deviceScaleFactor: DPR, mobile: true });
  await send("Page.enable");
  await send("Page.navigate", { url: BASE });
  await sleep(1200);
  await ev("localStorage.setItem('dorm.token','qa-mock-token');'ok'");
  await send("Page.navigate", { url: BASE + "/?flat=1&r=me#me" });
  await sleep(2600);

  let bad = 0;
  const ok = (cond, label, extra = "") => {
    if (!cond) bad++;
    console.log((cond ? "OK   " : "FAIL ") + label + (extra ? "  " + extra : ""));
  };

  // 1) 进入订阅管理
  await ev(`(() => { const b = document.querySelector('.listrow[data-key="sub"] .listrow__value'); if (b) b.click(); return !!b; })()`);
  await sleep(120);
  const enter = await ev(`(() => {
    const p = document.querySelector('.ordpage');
    if (!p) return null;
    const row = document.querySelector('.ordrow');
    return {
      anim: getComputedStyle(p).animationName,
      dur: getComputedStyle(p).animationDuration,
      op: +getComputedStyle(p).opacity,
      rowAnim: row ? getComputedStyle(row).animationName : null,
      rowDelay: row ? getComputedStyle(row).animationDelay : null,
    };
  })()`);
  ok(!!enter, "订阅管理已挂载");
  ok(enter && enter.anim.includes("ordIn"), "入场动画 ordIn", JSON.stringify(enter));
  ok(enter && enter.rowAnim === "ordRowIn", "订单行入场 ordRowIn", "delay=" + (enter && enter.rowDelay));

  // 2) 等动画结束，点返回，检查退出态
  await sleep(500);
  await ev(`(() => { document.querySelector('.ordpage__back')?.click(); return 'ok'; })()`);
  await sleep(70);
  const exit = await ev(`(() => {
    const p = document.querySelector('.ordpage');
    return p ? { closing: p.getAttribute('data-closing'), anim: getComputedStyle(p).animationName, op: +getComputedStyle(p).opacity } : null;
  })()`);
  ok(exit && exit.closing === "1", "返回时进入 closing 态", exit && JSON.stringify(exit));
  ok(exit && exit.anim.includes("ordOut"), "退出动画 ordOut", exit && exit.anim);
  await sleep(320);
  const gone = await ev(`!document.querySelector('.ordpage')`);
  ok(gone, "动画结束后已卸载");

  // 3) 意见反馈入场/退出
  await ev(`(() => { const b = document.querySelector('.listrow[data-key="feedback"] .listrow__value'); if (b) b.click(); return !!b; })()`);
  await sleep(120);
  const fbIn = await ev(`(() => { const f = document.querySelector('.fb'); return f ? { anim: getComputedStyle(f).animationName, op: +getComputedStyle(f).opacity } : null; })()`);
  ok(fbIn && fbIn.anim.includes("fbPageIn"), "反馈页入场 fbPageIn", fbIn && JSON.stringify(fbIn));
  await sleep(400);
  await ev(`(() => { document.querySelector('.fb__back')?.click(); return 'ok'; })()`);
  await sleep(70);
  const fbOut = await ev(`(() => { const f = document.querySelector('.fb'); return f ? { closing: f.getAttribute('data-closing'), anim: getComputedStyle(f).animationName } : null; })()`);
  ok(fbOut && fbOut.closing === "1", "反馈返回进入 closing 态", fbOut && JSON.stringify(fbOut));
  ok(fbOut && fbOut.anim.includes("fbPageOut"), "反馈退出动画 fbPageOut", fbOut && fbOut.anim);
  await sleep(320);
  ok(await ev(`!document.querySelector('.fb')`), "反馈页已卸载");

  console.log(bad === 0 ? "ALL PASS" : `${bad} 项不符`);
  ws.close();
  chrome.kill();
  process.exit(bad === 0 ? 0 : 1);
}

main().catch((e) => { console.error("ERR", e.message); process.exit(2); });
