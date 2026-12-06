// 验证「未订阅点立即签到」的前端拦截：服务端 402 → 提示条 → 去开通 → 支付页
// 用法：node qa/probe_paywall_ui.cjs   （不联网、不发支付请求，全部 API 走本地 mock）
const { spawn } = require("child_process");
const http = require("http");
const fs = require("fs");
const path = require("path");

const CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const PORT = 9451;
const WEB = 5292;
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

const LOC = { id: 1, name: "宿舍", lat: "31.677381", lng: "118.555756", is_default: true };
const SCHED = [{ id: 1, sign_time: "22:00", mode: "daily", location_id: 1, enabled: true, remark: "" }];

let runCalls = 0;

function mockFor(url, method) {
  const p = new URL(url).pathname;
  if (p === "/api/auth/me") return { id: 1, username: "qa", nickname: "QA" };
  if (p === "/api/dorm-account") return { bound: true, student_id: "2024001", nickname: "QA" };
  if (p === "/api/locations") return [LOC];
  if (p === "/api/schedules") return SCHED;
  if (p === "/api/logs/stats") return { total: 0, ok: 0, month_ok: 0 };
  if (p === "/api/logs") return [];
  if (p === "/api/pay/membership")
    return { active: false, expire_at: null, days_left: 0, paywall: { enabled: true, start_at: "2026-12-07 15:30:00", enforced: true, seconds_left: 0 } };
  if (p === "/api/pay/plans")
    return [
      { code: "month", name: "晚寝提醒 · 包月", price: "2.00", orig_price: "", badge: "" },
      { code: "year", name: "晚寝提醒 · 包年", price: "22.00", orig_price: "24.00", badge: "推荐" },
    ];
  if (p === "/api/pay/orders") return [];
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
  const profile = path.join(require("os").tmpdir(), "qa-paywall-" + Date.now());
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
      // 立即签到 → 402 付费墙
      if (/\/api\/schedules\/\d+\/run$/.test(new URL(request.url).pathname)) {
        runCalls += 1;
        const body = Buffer.from(JSON.stringify({
          success: false,
          msg: "晚寝提醒订阅已到期，开通后可继续签到",
          data: { code: "PAYWALL", paywall: { enabled: true, start_at: "2026-12-07 15:30:00", enforced: true } },
        })).toString("base64");
        send(ws, "Fetch.fulfillRequest", {
          requestId,
          responseCode: 402,
          responseHeaders: [{ name: "Content-Type", value: "application/json" }, ...cors],
          body,
        }).catch(() => {});
        return;
      }
      const body = Buffer.from(JSON.stringify({ success: true, data: mockFor(request.url, request.method) })).toString("base64");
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

  await send(ws, "Page.addScriptToEvaluateOnNewDocument", {
    source: `try{localStorage.setItem('dorm.token','qa.mock.token');localStorage.setItem('dorm.notice.seen','20261206a');}catch(e){}`,
  });

  ws.addEventListener("message", (m) => {
    const d = JSON.parse(m.data);
    if (d.method === "Runtime.exceptionThrown") {
      const t = d.params.exceptionDetails;
      console.log("JS_ERROR", (t.exception && (t.exception.description || t.exception.value)) || t.text);
    }
  });

  const results = [];
  const check = (name, ok, extra = "") => {
    results.push({ name, ok });
    console.log((ok ? "PASS " : "FAIL ") + name + (extra ? "  " + extra : ""));
  };
  const evalJs = async (expr) => {
    const r = await send(ws, "Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true });
    return r.result.value;
  };

  await send(ws, "Page.navigate", { url: `http://127.0.0.1:${WEB}/#home` });
  let ready = false;
  for (let i = 0; i < 50; i++) {
    ready = await evalJs(`!!document.querySelector('.hero__cta')`);
    if (ready) break;
    await sleep(200);
  }
  check("首页签到按钮已渲染", ready === true);

  await evalJs(`(() => { const b = document.querySelector('.hero__cta'); if (b) b.click(); return !!b; })()`);
  await sleep(900);

  const toast = await evalJs(`(() => {
    const t = document.querySelector('.toast');
    if (!t) return null;
    return {
      text: (t.querySelector('.toast__text') || {}).textContent || '',
      action: (t.querySelector('.toast__action') || {}).textContent || '',
      tone: t.getAttribute('data-tone') || '',
    };
  })()`);

  check("点签到后出现提示条", !!toast, JSON.stringify(toast));
  check("提示条说明订阅到期", !!toast && toast.text.includes("订阅"), toast ? toast.text : "");
  check("提示条带「去开通」动作", !!toast && toast.action.trim() === "去开通", toast ? toast.action : "");
  check("提示条为错误态", !!toast && toast.tone === "err", toast ? toast.tone : "");
  check("只发起了一次签到请求（未重试）", runCalls === 1, "runCalls=" + runCalls);
  check("拦截时未进入支付页（等用户确认）", (await evalJs(`!!document.querySelector('.paypage')`)) === false);

  await evalJs(`(() => { const b = document.querySelector('.toast__action'); if (b) b.click(); return !!b; })()`);
  await sleep(900);
  const payOpen = await evalJs(`!!document.querySelector('.paypage')`);
  check("点「去开通」打开支付页", payOpen === true);

  const plans = await evalJs(`(() => document.querySelectorAll('.payplan, [class*=plan]').length)()`);
  check("支付页有套餐可选", plans > 0, "planNodes=" + plans);

  const failed = results.filter((r) => !r.ok);
  console.log(failed.length ? `\nHAS_FAILURE ${failed.length}` : `\nALL_PASS ${results.length}/${results.length}`);

  try { ws.close(); } catch {}
  try { chrome.kill(); } catch {}
  try { server.close(); } catch {}
  process.exit(failed.length ? 1 : 0);
}

main().catch((e) => {
  console.log("ERR", e.message);
  process.exit(1);
});
