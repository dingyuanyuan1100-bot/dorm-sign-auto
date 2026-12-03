// 累计签到口径探针：验证「累计签到」显示的是开户以来全部成功次数，而不是本月
// 两档后端：
//   1) 新后端：/api/logs/stats 返回 ok_total，直接采用
//   2) 线上旧后端：/api/logs/stats 404，前端退回全量列表数（接口上限 200）
const { spawn } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const PORT = 9471;
const BASE = "http://127.0.0.1:5275";
const W = 390;
const H = 867;
const DPR = 2;

const pad = (n) => String(n).padStart(2, "0");
const fmt = (d) =>
  `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;

// 造 n 条成功 + m 条失败，跨最近 6 个月（本月也有若干条）
function makeLogs(ok, fail) {
  const now = new Date();
  const rows = [];
  let id = 1;
  for (let i = 0; i < ok; i++) {
    const d = new Date(now.getFullYear(), now.getMonth() - (i % 6), 1 + (i % 27), 22, 10, 0);
    rows.push({ id: id++, run_at: fmt(d), success: true, msg: "签到成功" });
  }
  for (let i = 0; i < fail; i++) {
    const d = new Date(now.getFullYear(), now.getMonth() - (i % 6), 2 + i, 22, 20, 0);
    rows.push({ id: id++, run_at: fmt(d), success: false, msg: "签到失败" });
  }
  rows.sort((a, b) => (a.run_at < b.run_at ? 1 : -1));
  return rows;
}

function monthOk(rows) {
  const now = new Date();
  return rows.filter((r) => {
    if (!r.success) return false;
    const [y, m] = r.run_at.split(" ")[0].split("-").map(Number);
    return y === now.getFullYear() && m === now.getMonth() + 1;
  }).length;
}

const CASES = [
  { key: "新后端", statsStatus: 200, statsBody: { ok_total: 128 }, logs: makeLogs(128, 9), want: 128 },
  { key: "旧后端", statsStatus: 404, statsBody: null, logs: makeLogs(87, 12), want: 87 },
];

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const getJSON = async (url) => (await fetch(url)).json();

let current = CASES[0];

function bodyFor(url) {
  const p = new URL(url).pathname.replace(/\/+$/, "");
  if (p === "/api/logs/stats") return current.statsBody;
  if (p === "/api/logs") return current.logs;
  if (p === "/api/auth/me") return { username: "20230001", has_dorm_account: true, student_id: "20230001" };
  if (p === "/api/dorm-account") return { student_id: "20230001", nickname: "同学", bound: true };
  if (p === "/api/locations") return [];
  // 没有任务时首页给的是空态，日历卡根本不渲染，探针要有一条任务
  if (p === "/api/schedules") return [{ id: 1, title: "晚寝签到", enabled: 1, sign_time: "22:10", location_id: 1 }];
  if (p === "/api/pay/membership") return { active: false, expire_at: null, days_left: 0 };
  if (p === "/api/pay/plans") return [];
  return {};
}
function statusFor(url) {
  const p = new URL(url).pathname.replace(/\/+$/, "");
  if (p === "/api/logs/stats") return current.statsStatus;
  return 200;
}

async function main() {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "dormprobe-sign-"));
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
  const page = targets.find(t => t.type === "page");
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
    const code = statusFor(request.url);
    const payload = code === 200
      ? JSON.stringify({ success: true, data: bodyFor(request.url) })
      : JSON.stringify({ success: false, message: "Not Found" });
    await send("Fetch.fulfillRequest", {
      requestId,
      responseCode: code,
      responseHeaders: [
        { name: "Content-Type", value: "application/json; charset=utf-8" },
        { name: "Access-Control-Allow-Origin", value: "*" },
        { name: "Access-Control-Allow-Headers", value: "*" },
        { name: "Access-Control-Allow-Methods", value: "GET,POST,PUT,DELETE,OPTIONS" },
      ],
      body: Buffer.from(payload).toString("base64"),
    }).catch(() => {});
  });

  await send("Emulation.setDeviceMetricsOverride", { width: W, height: H, deviceScaleFactor: DPR, mobile: true });
  await send("Page.enable");
  await send("Page.navigate", { url: BASE });
  await sleep(1200);
  await send("Runtime.evaluate", {
    expression: "localStorage.setItem('dorm.token','qa-mock-token');'ok'",
    returnByValue: true,
  });

  let bad = 0;
  for (const c of CASES) {
    current = c;
    await send("Page.navigate", { url: BASE + "/?flat=1&r=home&t=" + encodeURIComponent(c.key) });
    await sleep(2800);
    const r = await send("Runtime.evaluate", {
      expression: `(() => {
        const v = document.querySelector('.signcal__statvalue');
        const cal = document.querySelector('.signcal');
        return { shown: v ? v.textContent.trim() : null, hasCal: !!cal, body: document.body.innerText.slice(0, 40) };
      })()`,
      returnByValue: true,
    });
    const got = r.result.value;
    const shown = Number(got.shown);
    const mOk = monthOk(c.logs);
    const ok = shown === c.want;
    const notMonthly = shown !== mOk;
    if (!ok) bad++;
    console.log(
      (ok ? "OK   " : "FAIL ") + c.key.padEnd(6),
      `显示=${got.shown} 期望=${c.want}（本月成功 ${mOk} 条）`,
      `| 非本月口径=${notMonthly ? "是" : "否"}`,
      `| 日历卡=${got.hasCal ? "在" : "缺"}`,
    );
  }
  const shot = await send("Page.captureScreenshot", { format: "png" });
  fs.writeFileSync(path.join(__dirname, "sign-total.png"), Buffer.from(shot.data, "base64"));
  console.log(bad === 0 ? "ALL PASS" : `${bad} 项不符`);
  ws.close();
  chrome.kill();
  process.exit(bad === 0 ? 0 : 1);
}

main().catch((e) => { console.error("ERR", e.message); process.exit(2); });
