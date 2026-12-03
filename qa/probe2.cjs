const { spawn } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const PORT = 9443;
const BASE = "http://127.0.0.1:5275";
const W = 390,
  H = 867,
  DPR = 2;

const MOCK = {
  "/api/auth/me": { username: "20230001", has_dorm_account: true, student_id: "20230001" },
  "/api/dorm-account": { student_id: "20230001", nickname: "同学", bound: true },
  "/api/locations": [],
  "/api/schedules": [{ id: 1, enabled: true, run_time: "23:30", name: "晚寝签到", location_name: "3 号公寓 · 502" }],
  "/api/logs": [],
  "/api/pay/membership": { active: true, expire_at: "2027-01-03 23:59:59", days_left: 30 },
  "/api/pay/plans": [],
  "/api/pay/orders": [],
  "/api/logs/stats": { ok_total: 86 },
};
function bodyFor(url) {
  const u = new URL(url);
  const p = u.pathname.replace(/\/+$/, "");
  for (const k of Object.keys(MOCK)) if (p === k) return MOCK[k];
  return {};
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const getJSON = async (url) => (await fetch(url)).json();

(async () => {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "dormprobe2-"));
  const chrome = spawn(
    CHROME,
    [
      "--headless=new",
      "--disable-gpu",
      "--hide-scrollbars",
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
  const targets = await getJSON("http://127.0.0.1:" + PORT + "/json/list");
  const page = targets.find((t) => t.type === "page");
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((res, rej) => {
    ws.onopen = res;
    ws.onerror = rej;
  });
  let id = 0;
  const pending = new Map();
  const send = (m, p = {}) =>
    new Promise((res, rej) => {
      const mid = ++id;
      pending.set(mid, { res, rej });
      ws.send(JSON.stringify({ id: mid, method: m, params: p }));
    });
  const logs = [];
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
      } else send("Fetch.continueRequest", { requestId }).catch(() => {});
    }
    if (msg.method === "Runtime.consoleAPICalled") logs.push(msg.params.args.map((a) => a.value || a.description).join(" "));
    if (msg.method === "Runtime.exceptionThrown") logs.push("EXC " + JSON.stringify(msg.params.exceptionDetails.exception?.description || msg.params.exceptionDetails.text));
  };
  await send("Page.enable");
  await send("Runtime.enable");
  await send("Fetch.enable", { patterns: [{ urlPattern: "*", requestStage: "Request" }] });
  await send("Emulation.setDeviceMetricsOverride", { width: W, height: H, deviceScaleFactor: DPR, mobile: true });
  await send("Page.navigate", { url: BASE + "/?flat=1" });
  await sleep(900);
  await send("Runtime.evaluate", { expression: "localStorage.setItem('dorm.token','qa-mock-token');'ok'" });
  await send("Page.navigate", { url: BASE + "/?flat=1&r=" + (process.argv[2]||"me") + "#" + (process.argv[2]||"me") });
  await sleep(2800);

  const ev = async (expr) => {
    const r = await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) return "EXC " + (r.exceptionDetails.exception?.description || r.exceptionDetails.text);
    return r.result?.value;
  };

  console.log("bodyText:", String(await ev("document.body.innerText")).slice(0, 200).replace(/\n/g, " | "));
  console.log("stat value:", await ev("document.querySelector('.signcal__statvalue')?.textContent + ' / label:' + document.querySelector('.signcal__statlabel')?.textContent"));
  console.log("listrows:", await ev("document.querySelectorAll('.listrow').length"));
  console.log("buttons in listcard:", await ev("document.querySelectorAll('.listrow__value').length"));
  console.log("dormBack type:", await ev("typeof window.__dormBack"));
  console.log("click sub:", await ev(`(() => { const b=document.querySelector('.listrow[data-key="sub"] .listrow__value'); if(!b) return 'no'; b.dispatchEvent(new MouseEvent('click',{bubbles:true,cancelable:true,view:window})); return 'dispatched'; })()`));
  await sleep(900);
  console.log("ordpage after click:", await ev("!!document.querySelector('.ordpage')"));
  console.log("screen html snippet:", String(await ev("document.querySelector('.screen')?.innerHTML")).slice(0, 400));
  console.log("console logs:", logs.slice(-10));
  ws.close();
  chrome.kill();
  try {
    fs.rmSync(profile, { recursive: true, force: true });
  } catch {}
})();
