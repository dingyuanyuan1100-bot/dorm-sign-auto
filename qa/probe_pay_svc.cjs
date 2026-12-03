// 服务包含卡状态位探针：三种订阅态下，状态文案正确且不与标题重叠
const { spawn } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const PORT = 9468;
const BASE = "http://127.0.0.1:5275";
const W = 390;
const H = 867;
const DPR = 2;

// 三档会员态
const STATES = [
  { key: "active", ms: { active: true, expire_at: "2027-01-03 23:59:59", days_left: 30 }, want: "剩余 30 天" },
  { key: "none", ms: { active: false, expire_at: null, days_left: 0 }, want: "未订阅" },
  { key: "expired", ms: { active: false, expire_at: "2026-11-01 23:59:59", days_left: 0 }, want: "已过期" },
];

const MOCK = {
  "/api/auth/me": { username: "20230001", has_dorm_account: true, student_id: "20230001" },
  "/api/dorm-account": { student_id: "20230001", nickname: "同学", bound: true },
  "/api/locations": [],
  "/api/schedules": [],
  "/api/logs": [],
  "/api/logs/stats": { ok_total: 86 },
  "/api/pay/membership": STATES[0].ms,
  "/api/pay/plans": [
    { code: "month", months: 1, price: "2.00", orig_price: "" },
    { code: "year", months: 12, price: "22.00", orig_price: "24.00" },
  ],
  "/api/pay/orders": [],
};
function bodyFor(url) {
  const p = new URL(url).pathname.replace(/\/+$/, "");
  for (const k of Object.keys(MOCK)) if (p === k) return MOCK[k];
  return {};
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const getJSON = async (url) => (await fetch(url)).json();

async function main() {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "dormprobe-svc-"));
  const chrome = spawn(
    CHROME,
    [
      "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-proxy-server",
      "--force-device-scale-factor=" + DPR,
      "--remote-debugging-port=" + PORT,
      "--user-data-dir=" + profile,
      "about:blank",
    ],
    { stdio: "ignore" },
  );
  for (let i = 0; i < 60; i++) {
    try { if (await getJSON("http://127.0.0.1:" + PORT + "/json/version")) break; } catch {}
    await sleep(200);
  }
  const targets = await getJSON("http://127.0.0.1:" + PORT + "/json/list");
  const page = targets.find((t) => t.type === "page");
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
    if (!/\/api\//.test(request.url)) {
      await send("Fetch.continueRequest", { requestId }).catch(() => {});
      return;
    }
    await send("Fetch.fulfillRequest", {
      requestId,
      responseCode: 200,
      responseHeaders: [
        { name: "Content-Type", value: "application/json; charset=utf-8" },
        { name: "Access-Control-Allow-Origin", value: "*" },
        { name: "Access-Control-Allow-Headers", value: "*" },
        { name: "Access-Control-Allow-Methods", value: "GET,POST,PUT,DELETE,OPTIONS" },
      ],
      body: Buffer.from(JSON.stringify({ success: true, data: bodyFor(request.url) })).toString("base64"),
    }).catch(() => {});
  });

  await send("Emulation.setDeviceMetricsOverride", { width: W, height: H, deviceScaleFactor: DPR, mobile: true });
  await send("Page.enable");
  // 先落一个 token，否则「我的」是未登录态，入口卡点了不跳支付页
  await send("Page.navigate", { url: BASE });
  await sleep(1200);
  await send("Runtime.evaluate", {
    expression: "localStorage.setItem('dorm.token','qa-mock-token');'ok'",
    returnByValue: true,
  });

  let bad = 0;
  for (const st of STATES) {
    MOCK["/api/pay/membership"] = st.ms;
    await send("Page.navigate", { url: BASE + "/?flat=1&r=me&t=" + st.key + "#me" });
    await sleep(2600);
    await send("Runtime.evaluate", {
      expression: `(() => {
        const c = document.querySelector('.bookcard[data-k="night"]');
        if (c) c.click();
        return !!c;
      })()`,
      returnByValue: true,
    });
    await sleep(1200);

    const dbg = await send("Runtime.evaluate", {
      expression: `(() => ({
        hash: location.hash,
        hasCard: !!document.querySelector('.bookcard[data-k="night"]'),
        hasPay: !!document.querySelector('.paypage'),
        hasSvc: !!document.querySelector('.svc'),
        bodyCls: document.body.className,
        txt: document.body.innerText.slice(0, 60),
      }))()`,
      returnByValue: true,
    });
    console.log("  dbg:", JSON.stringify(dbg).slice(0, 400));

    const r = await send("Runtime.evaluate", {
      expression: `(() => {
        const g = (s) => { const e = document.querySelector(s); if (!e) return null;
          const b = e.getBoundingClientRect(); const cs = getComputedStyle(e);
          return { x: b.x, y: b.y, w: b.width, h: b.height, text: e.textContent.trim(), fs: cs.fontSize, color: cs.color }; };
        const svc = document.querySelector('.svc');
        const sb = svc ? svc.getBoundingClientRect() : null;
        const scale = sb ? sb.width / 350 : 1;
        return { title: g('.svc__title'), state: g('.svc__state'), scale };
      })()`,
      returnByValue: true,
    });
    const v = r.result.value;
    const s = v.scale || 1;
    const title = v.title, state = v.state;
    const gap = state && title ? (state.x - (title.x + title.w)) / s : null;
    const okText = state && state.text === st.want;
    const okGap = gap !== null && gap >= 0;
    const okInside = state ? state.x + state.w <= (v.title ? 1e9 : 1e9) : false;
    if (!okText || !okGap) bad++;
    console.log(
      (okText && okGap ? "OK   " : "FAIL ") + st.key.padEnd(8),
      `text=${JSON.stringify(state && state.text)} want=${JSON.stringify(st.want)}`,
      `| 标题-状态间距=${gap === null ? "n/a" : gap.toFixed(1)}px`,
      `| 字号=${state && state.fs} 色=${state && state.color}`,
    );
  }
  console.log(bad === 0 ? "ALL PASS" : `${bad} 项不符`);
  ws.close();
  chrome.kill();
  process.exit(bad === 0 ? 0 : 1);
}

main().catch((e) => { console.error("ERR", e.message); process.exit(2); });
