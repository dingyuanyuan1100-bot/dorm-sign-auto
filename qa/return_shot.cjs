// 校验 /api/pay/return 回落页：CDP 强制 390×760，避免 Windows 下 Chrome 最小窗口宽度把版心挤偏
const { spawn } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const PORT = 9442;
const W = 390,
  H = 760,
  DPR = 2;
const file = process.argv[2] || path.join(__dirname, "pay_return_preview.html");
const outFile = process.argv[3] || path.join(__dirname, "pay_return_cdp.png");

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const getJSON = async (url) => (await fetch(url)).json();

async function main() {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "dormret-"));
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
  await send("Emulation.setDeviceMetricsOverride", {
    width: W,
    height: H,
    deviceScaleFactor: DPR,
    mobile: true,
  });
  await send("Page.navigate", { url: "file:///" + file.replace(/\\/g, "/") });
  // 等自动回跳的 setTimeout(900) 走完，确认页面不会被 intent:// 导航走
  await sleep(1800);

  const box = await send("Runtime.evaluate", {
    expression: `(() => {
      const c = document.querySelector('.card');
      const r = c.getBoundingClientRect();
      return JSON.stringify({
        vw: innerWidth, vh: innerHeight,
        left: +r.left.toFixed(1), right: +r.right.toFixed(1),
        width: +r.width.toFixed(1), height: +r.height.toFixed(1),
        cardStillThere: true,
        href: location.href.slice(0, 20),
      });
    })()`,
    returnByValue: true,
  });
  console.log("card:", box.result.value);

  const shot = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
  fs.writeFileSync(outFile, Buffer.from(shot.data, "base64"));
  console.log("saved", outFile);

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
