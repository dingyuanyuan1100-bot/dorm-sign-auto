// 「我的」页滚动稳定性探针：验证头部元素在滚动时几何不变、列表单独滚动
const { spawn } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const PORT = 9466;
const BASE = "http://127.0.0.1:5275";
const DPR = 2;

const MOCK = {
  "/api/auth/me": { username: "20230001", has_dorm_account: true, student_id: "20230001" },
  "/api/dorm-account": { student_id: "20230001", nickname: "同学", bound: true },
  "/api/locations": [],
  "/api/schedules": [{ id: 1, enabled: true, run_time: "23:30", name: "晚寝签到", location_name: "3 号公寓 · 502" }],
  "/api/logs": [],
  "/api/logs/stats": { ok_total: 86 },
  "/api/pay/membership": { active: true, expire_at: "2027-01-03 23:59:59", days_left: 30 },
  "/api/pay/plans": [],
  "/api/pay/orders": [],
};
function bodyFor(url) {
  const p = new URL(url).pathname.replace(/\/+$/, "");
  for (const k of Object.keys(MOCK)) if (p === k) return MOCK[k];
  return {};
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const getJSON = async (url) => (await fetch(url)).json();

async function run(H, label) {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "dormprobe-me-"));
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
  for (let i = 0; i < 60; i++) {
    try {
      if (await getJSON("http://127.0.0.1:" + PORT + "/json/version")) break;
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
  };
  await send("Page.enable");
  await send("Runtime.enable");
  await send("Fetch.enable", { patterns: [{ urlPattern: "*", requestStage: "Request" }] });
  await send("Emulation.setDeviceMetricsOverride", { width: 390, height: H, deviceScaleFactor: DPR, mobile: true });
  await send("Page.navigate", { url: BASE + "/?flat=1" });
  await sleep(900);
  await send("Runtime.evaluate", { expression: "localStorage.setItem('dorm.token','qa-mock-token');'ok'" });
  await send("Page.navigate", { url: BASE + "/?flat=1&r=me#me" });
  await sleep(2600);

  const ev = async (expr) => {
    const r = await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) return "EXC " + (r.exceptionDetails.exception?.description || r.exceptionDetails.text);
    return r.result?.value;
  };

  const probe = `(() => {
    const pick = (sel) => {
      const el = document.querySelector(sel);
      if (!el) return null;
      const r = el.getBoundingClientRect();
      return [Math.round(r.left*10)/10, Math.round(r.top*10)/10, Math.round(r.width*10)/10, Math.round(r.height*10)/10];
    };
    const body = document.querySelector('.mebody');
    const page = document.querySelector('.mepage');
    return {
      title: pick('.page-title'),
      account: pick('.account'),
      night: pick('.bookcard[data-k="night"]'),
      study: pick('.bookcard[data-k="study"]'),
      list: pick('.listcard'),
      logout: pick('.logout'),
      bodyTop: body ? Math.round(body.getBoundingClientRect().top) : null,
      bodyH: body ? Math.round(body.clientHeight) : null,
      bodyScrollH: body ? body.scrollHeight : null,
      scrollTop: body ? Math.round(body.scrollTop) : null,
      pageScroll: page ? Math.round(page.scrollTop) : null,
      veil: page ? getComputedStyle(page).getPropertyValue('--me-veil').trim() : null,
    };
  })()`;

  const at0 = await ev(probe);
  await ev(`(() => { const b=document.querySelector('.mebody'); if(b) b.scrollTop = 70; return 1; })()`);
  await sleep(300);
  const at70 = await ev(probe);
  await ev(`(() => { const b=document.querySelector('.mebody'); if(b) b.scrollTop = 99999; return 1; })()`);
  await sleep(300);
  const atEnd = await ev(probe);

  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  console.log(`\n=== viewport 390x${H} (${label}) ===`);
  console.log("body 视口/内容:", at0.bodyH, "/", at0.bodyScrollH, " bodyTop:", at0.bodyTop, " scroll@70:", at70.scrollTop, " @end:", atEnd.scrollTop);
  console.log("标题固定 :", same(at0.title, at70.title) && same(at0.title, atEnd.title), at0.title);
  console.log("账户卡固定:", same(at0.account, at70.account) && same(at0.account, atEnd.account), at0.account);
  console.log("晚寝通固定:", same(at0.night, at70.night) && same(at0.night, atEnd.night), at0.night);
  console.log("学习通固定:", same(at0.study, at70.study) && same(at0.study, atEnd.study), at0.study);
  console.log("列表位移  :", JSON.stringify(at0.list), "->", JSON.stringify(atEnd.list));
  console.log("退出登录  :", JSON.stringify(at0.logout), "->", JSON.stringify(atEnd.logout), " 底边", (atEnd.logout[1] + atEnd.logout[3]).toFixed(1), "<= 导航顶", at0.bodyTop + at0.bodyH);
  console.log("整页自身滚动:", at0.pageScroll, at70.pageScroll, atEnd.pageScroll, " veil:", at0.veil, at70.veil);

  ws.close();
  chrome.kill();
  try {
    fs.rmSync(profile, { recursive: true, force: true });
  } catch {}
}

(async () => {
  await run(867, "目标机型");
  await run(740, "矮屏");
  await run(932, "长屏");
})();
