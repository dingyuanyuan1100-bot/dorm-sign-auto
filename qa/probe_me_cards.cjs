// 「我的」页入口卡探针：核对卡片 / 青柠圆底 / 图标的几何与字阶是否等于画布值
const { spawn } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const PORT = 9467;
const BASE = "http://127.0.0.1:5275";
const W = 390;
const H = 867;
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

async function main() {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "dormprobe-cards-"));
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
    if (!msg.id || !pending.has(msg.id)) return;
    const { res, rej } = pending.get(msg.id);
    pending.delete(msg.id);
    msg.error ? rej(new Error(msg.error.message)) : res(msg.result);
  };

  await send("Fetch.enable", { patterns: [{ urlPattern: "*/api/*" }] });
  ws.addEventListener("message", async (ev) => {
    const m = JSON.parse(ev.data);
    if (m.method !== "Fetch.requestPaused") return;
    const { requestId, request } = m.params;
    const body = JSON.stringify(bodyFor(request.url));
    await send("Fetch.fulfillRequest", {
      requestId,
      responseCode: 200,
      responseHeaders: [
        { name: "Content-Type", value: "application/json" },
        { name: "Access-Control-Allow-Origin", value: "*" },
        { name: "Access-Control-Allow-Headers", value: "*" },
        { name: "Access-Control-Allow-Methods", value: "GET,POST,PUT,DELETE,OPTIONS" },
      ],
      body: Buffer.from(body).toString("base64"),
    }).catch(() => {});
  });

  await send("Emulation.setDeviceMetricsOverride", {
    width: W,
    height: H,
    deviceScaleFactor: DPR,
    mobile: true,
  });
  await send("Page.enable");
  await send("Page.navigate", { url: BASE });
  await sleep(2600);

  // 进入「我的」
  const nav = await send("Runtime.evaluate", {
    expression: `(() => {
      const btns = [...document.querySelectorAll('nav button, .tabbar button, [data-nav]')];
      const t = btns.find(b => /我的/.test(b.textContent));
      if (t) { t.click(); return 'clicked'; }
      const any = [...document.querySelectorAll('button,div')].find(e => e.textContent.trim() === '我的');
      if (any) { any.click(); return 'fallback'; }
      return 'not-found';
    })()`,
    returnByValue: true,
  });
  await sleep(900);

  const dbg = await send("Runtime.evaluate", {
    expression: `(() => {
      const r = (el) => { if (!el) return null; const b = el.getBoundingClientRect(); return {x:+b.x.toFixed(2), y:+b.y.toFixed(2), w:+b.width.toFixed(2), h:+b.height.toFixed(2)}; };
      const stage = document.querySelector('.stage') || document.querySelector('[style*="scale("]');
      const card = document.querySelector('.bookcard[data-k="night"]');
      return {
        iw: window.innerWidth, ih: window.innerHeight,
        stageTag: stage ? stage.className || stage.tagName : null,
        stageRect: r(stage),
        stageTransform: stage ? getComputedStyle(stage).transform : null,
        mepage: r(document.querySelector('.mepage')),
        mehead: r(document.querySelector('.mehead')),
        cardRect: r(card),
        cardOffsetLeft: card ? card.offsetLeft : null,
        cardOffsetTop: card ? card.offsetTop : null,
        offsetParent: card && card.offsetParent ? (card.offsetParent.className || card.offsetParent.tagName) : null,
      };
    })()`,
    returnByValue: true,
  });
  console.log("DEBUG", JSON.stringify(dbg.result.value));

  const res = await send("Runtime.evaluate", {
    expression: `(() => {
      const pick = (sel) => {
        const el = document.querySelector(sel);
        if (!el) return null;
        const r = el.getBoundingClientRect();
        const cs = getComputedStyle(el);
        return {
          x: +r.x.toFixed(2), y: +r.y.toFixed(2),
          w: +r.width.toFixed(2), h: +r.height.toFixed(2),
          r: cs.borderTopLeftRadius, fs: cs.fontSize, fw: cs.fontWeight, lh: cs.lineHeight,
        };
      };
      return {
        nav: ${JSON.stringify(nav.result?.value || "")},
        night: pick('.bookcard[data-k="night"]'),
        study: pick('.bookcard[data-k="study"]'),
        nightIco: pick('.bookcard[data-k="night"] .bookcard__ico'),
        studyIco: pick('.bookcard[data-k="study"] .bookcard__ico'),
        nightSvg: pick('.bookcard[data-k="night"] svg'),
        nightLabel: pick('.bookcard[data-k="night"] .bookcard__label'),
        listcard: pick('.listcard'),
      };
    })()`,
    returnByValue: true,
  });

  const d = Object.assign({}, dbg.result.value, res.result.value);
  const s = d.mepage.w / 390; // 舞台整体缩放（量的是缩放后的屏幕坐标，需还原为设计 px）
  const scale = (v) => +(v / s).toFixed(2);
  const rel = (a, b) => +((a - b) / s).toFixed(2);
  const card = d.cardRect;
  const cards = {
    night: {
      x: d.cardOffsetLeft, y: d.cardOffsetTop,
      w: scale(card.w), h: scale(card.h),
      icoW: scale(d.nightIco.w), icoH: scale(d.nightIco.h),
      icoDX: rel(d.nightIco.x, card.x), icoDY: rel(d.nightIco.y, card.y),
      svgW: scale(d.nightSvg.w), svgH: scale(d.nightSvg.h),
      fs: d.nightLabel.fs, fw: d.nightLabel.fw, lh: d.nightLabel.lh,
      labelDY: rel(d.nightLabel.y, card.y),
    },
    study: {
      x: rel(d.study.x, d.mepage.x), y: rel(d.study.y, d.mepage.y),
      w: scale(d.study.w), h: scale(d.study.h),
    },
  };
  const want = {
    "night 卡片": { x: 41, y: 260, w: 130, h: 88 },
    "study 卡片": { x: 221, y: 260, w: 130, h: 88 },
    "晚寝通圆底": { icoW: 33, icoH: 33, icoDX: 48.5, icoDY: 11 }, // 画布 47.6 是 0.38° 旋转后的外观值，几何上居中即 48.5
    "晚寝通图标": { svgW: 18, svgH: 18 },
    "晚寝通文字": { fs: "16px", fw: "700", lh: "24px", labelDY: 53 },
  };
  const got = {
    "night 卡片": cards.night,
    "study 卡片": cards.study,
    "晚寝通圆底": cards.night,
    "晚寝通图标": cards.night,
    "晚寝通文字": cards.night,
  };
  console.log(`scale=${s.toFixed(4)}  offsetLeft/Top=${d.cardOffsetLeft}/${d.cardOffsetTop}  offsetParent=${d.offsetParent}`);
  let bad = 0;
  for (const k of Object.keys(want)) {
    const g = got[k] || {};
    const issues = Object.entries(want[k]).filter(([f, v]) => {
      const gv = g[f];
      return typeof v === "number" ? Math.abs(gv - v) > 0.6 : gv !== v;
    });
    bad += issues.length;
    console.log(
      (issues.length ? "FAIL " : "OK   ") + k.padEnd(8),
      JSON.stringify(g),
      issues.length ? "→ " + issues.map(([f, v]) => `${f} want ${v} got ${g[f]}`).join("; ") : "",
    );
  }
  console.log(bad === 0 ? "ALL PASS" : `${bad} 项不符`);
  ws.close();
  chrome.kill();
  process.exit(bad === 0 ? 0 : 1);
}

main().catch((e) => {
  console.error("ERR", e.message);
  process.exit(2);
});
