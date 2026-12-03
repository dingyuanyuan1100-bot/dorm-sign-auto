import { useCallback, useEffect, useRef, useState } from "react";
import { App as CapApp } from "@capacitor/app";
import { Browser } from "@capacitor/browser";
import { payApi } from "../api";
import { useApp } from "../state";
import { Sheet } from "../ui/Chrome";
import { useBackClose } from "../ui/back";
import dogImg from "../assets/pay-dog.webp";
import stairsImg from "../assets/pay-stairs.webp";
import decPctA from "../assets/pay-dec-pct-a.webp";
import decRing from "../assets/pay-dec-ring.webp";
import decDash from "../assets/pay-dec-dash.webp";
import decPctB from "../assets/pay-dec-pct-b.webp";
import bgImg from "../assets/pay-bg.webp";
import qrcode from "qrcode-generator";

// 几何取自画布「Frame 6」(146:191, 383×845)：
// 标题 51 / 主视觉 162 / 价格卡 458 / 服务包含卡 568 / 说明 690 / 按钮 747 / 协议 814。
const PLANS = [
  { code: "month", label: "包月" },
  { code: "year", label: "包年" },
];

const BENEFITS = ["每日晚寝签到提醒", "学期签到记录与统计"];

const FALLBACK = {
  month: { code: "month", months: 1, price: "2.00", orig_price: "" },
  year: { code: "year", months: 12, price: "22.00", orig_price: "24.00" },
};

const CHANNELS = [
  { key: "wxpay", label: "微信支付" },
  { key: "alipay", label: "支付宝" },
];

// 后端订单状态是数字：0 待支付 / 1 已支付 / 2 关闭 / 3 退款
const isPaid = (s) => s === 1 || s === "1" || s === "paid";
const isClosed = (s) => s === 2 || s === "2" || s === "closed";

const yuan = (v) => {
  const n = Number(v);
  return Number.isFinite(n) ? n.toFixed(2) : "0.00";
};

// 深链 scheme：与 AndroidManifest 的 intent-filter、后端 APP_SCHEME 保持一致
const SCHEME = "dormsign";

const isNative = () =>
  typeof window !== "undefined" && !!window.Capacitor?.isNativePlatform?.();

/** 从 pay_info 形态推断发起方式；后端给了 pay_kind 就以它为准 */
function kindOf(info) {
  const s = String(info || "").trim();
  if (!s) return "jump";
  if (s.startsWith("<")) return "html";
  if (/^https?:\/\//i.test(s)) return "jump";
  if (/bizpayurl/i.test(s)) return "qrcode"; // 微信扫码支付的内容，不能当链接打开
  // scheme 必须带 host（weixin://dl/… 才行），残缺的 weixin:// 交给二维码兜底
  if (/^(weixin|alipays|alipay|alipayqr):\/\/[^/?#]/i.test(s)) return "scheme";
  return "qrcode";
}

/** 打开支付：
 *  - scheme：weixin:// / alipays:// 直接交给系统唤起微信、支付宝
 *    （Capacitor 的 WebViewClient 会把非本站 scheme 转成 Intent.ACTION_VIEW）
 *  - jump：系统浏览器 / 新标签打开收银台，在里面走微信 H5 或支付宝 WAP 支付
 *  - qrcode / html：没有可直接打开的地址，交给页面上的二维码兜底
 */
async function openPay(info, kind) {
  const url = String(info || "");
  if (!url) return false;
  const k = kind || kindOf(url);

  if (k === "scheme") {
    try {
      window.location.href = url;
      return true;
    } catch {
      return false;
    }
  }
  if (k !== "jump") return false;

  if (isNative()) {
    try {
      await Browser.open({ url, presentationStyle: "fullscreen" });
      return true;
    } catch {
      /* 落到下面的 H5 通道 */
    }
  }
  try {
    const a = document.createElement("a");
    a.href = url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    document.body.appendChild(a);
    a.click();
    a.remove();
    return true;
  } catch {
    return false;
  }
}

/** 二维码内容 → 内联 SVG（离线生成，不走任何外链） */
function qrSvg(text) {
  try {
    const qr = qrcode(0, "M");
    qr.addData(text);
    qr.make();
    return qr.createSvgTag(4, 2);
  } catch {
    return "";
  }
}

function fmtDay(stamp) {
  if (!stamp) return "";
  const d = new Date(String(stamp).replace(/-/g, "/"));
  if (Number.isNaN(d.getTime())) return String(stamp).slice(0, 10);
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

function daysUntil(stamp) {
  if (!stamp) return 0;
  const d = new Date(String(stamp).replace(/-/g, "/"));
  if (Number.isNaN(d.getTime())) return 0;
  return Math.max(0, Math.ceil((d.getTime() - Date.now()) / 86400000));
}

function Chevron() {
  return (
    <svg width="7" height="14" viewBox="0 0 7 14" fill="none" aria-hidden>
      <path d="M6 1L1 7l5 6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

/* 支付渠道图标：矢量绘制。原来的 24px 位图在 2.8× 屏被放大到 26px，边缘必糊 */
function IconWeChat() {
  return (
    <svg width="26" height="26" viewBox="0 0 26 26" aria-hidden>
      <rect width="26" height="26" rx="7.5" fill="#07C160" />
      <g transform="translate(3.4 3.4) scale(0.792)">
        <path
          fill="#fff"
          d="M8.691 2.188C3.891 2.188 0 5.476 0 9.53c0 2.212 1.17 4.203 3.002 5.55a.59.59 0 0 1 .213.665l-.39 1.48c-.019.07-.048.141-.048.213 0 .163.13.295.29.295a.326.326 0 0 0 .167-.054l1.903-1.114a.864.864 0 0 1 .717-.098 10.16 10.16 0 0 0 2.837.403c.276 0 .543-.027.811-.05-.857-2.578.157-4.972 1.932-6.446 1.703-1.415 3.882-1.98 5.853-1.838-.576-3.583-4.196-6.348-8.596-6.348zM5.785 5.991c.642 0 1.162.529 1.162 1.18a1.17 1.17 0 0 1-1.162 1.178A1.17 1.17 0 0 1 4.623 7.17c0-.651.52-1.18 1.162-1.18zm5.813 0c.642 0 1.162.529 1.162 1.18a1.17 1.17 0 0 1-1.162 1.178 1.17 1.17 0 0 1-1.162-1.178c0-.651.52-1.18 1.162-1.18zm5.34 2.867c-1.797-.052-3.746.512-5.28 1.786-1.72 1.428-2.687 3.72-1.78 6.22.942 2.453 3.666 4.229 6.884 4.229.826 0 1.622-.12 2.361-.336a.722.722 0 0 1 .598.082l1.584.926a.272.272 0 0 0 .14.047c.134 0 .24-.111.24-.247 0-.06-.023-.12-.038-.177l-.327-1.233a.582.582 0 0 1-.023-.156.49.49 0 0 1 .201-.398C23.024 18.48 24 16.82 24 14.98c0-3.21-2.931-5.837-6.656-6.088V8.89c-.135-.01-.27-.027-.407-.03zm-2.53 3.274c.535 0 .969.44.969.982a.976.976 0 0 1-.969.983.976.976 0 0 1-.969-.983c0-.542.434-.982.97-.982zm4.844 0c.535 0 .969.44.969.982a.976.976 0 0 1-.969.983.976.976 0 0 1-.969-.983c0-.542.434-.982.969-.982z"
        />
      </g>
    </svg>
  );
}

/* 支付宝图标 = 蓝底白「支」，用文字渲染，任何 DPR 下都是锐的 */
function IconAlipay() {
  return (
    <span className="paychan__ali" aria-hidden>
      支
    </span>
  );
}

/* 订阅状态文案：未订阅 / 剩余 N 天 / 今日到期 / 已过期 */
function statusOf(ms) {
  if (!ms || ms.loaded === false) return { text: "", kind: "none" };
  const days = Number(ms.days_left || 0);
  if (ms.active) {
    return days > 0
      ? { text: `剩余 ${days} 天`, kind: "active" }
      : { text: "今日到期", kind: "active" };
  }
  const exp = String(ms.expire_at || "").slice(0, 10);
  return { text: exp ? "已过期" : "未订阅", kind: exp ? "expired" : "none" };
}

function IconCheck() {
  return (
    <svg width="11" height="11" viewBox="0 0 24 24" fill="none" aria-hidden>
      <path d="M5 12.5l4.5 4.5L19 7" stroke="currentColor" strokeWidth="3.4" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

/* 价格卡：两张各自斜切的圆角卡片，用「任意四边形 + 等半径倒角」生成 path。
   画布实测（383×100 视口）：绿卡左边 x=16.5，右边斜切 上190.6 → 下134.4；
   白卡右边 x=361.5，左边斜切 上241.3 → 下187.9；四角等半径圆角。 */
function roundedQuad(pts, r) {
  const n = pts.length;
  const len = (a, b) => Math.hypot(b[0] - a[0], b[1] - a[1]);
  const corners = pts.map((v, i) => {
    const p = pts[(i - 1 + n) % n];
    const q = pts[(i + 1) % n];
    const u1 = [(p[0] - v[0]) / len(p, v), (p[1] - v[1]) / len(p, v)];
    const u2 = [(q[0] - v[0]) / len(q, v), (q[1] - v[1]) / len(q, v)];
    const ang = Math.acos(Math.max(-1, Math.min(1, u1[0] * u2[0] + u1[1] * u2[1])));
    const t = Math.min((r / Math.tan(ang / 2)) || r, len(p, v) / 2, len(q, v) / 2);
    return {
      a: [v[0] + u1[0] * t, v[1] + u1[1] * t],
      b: [v[0] + u2[0] * t, v[1] + u2[1] * t],
      r: t * Math.tan(ang / 2),
      sweep: u1[0] * u2[1] - u1[1] * u2[0] > 0 ? 0 : 1,
    };
  });
  const f = (v) => Math.round(v * 100) / 100;
  let d = `M${f(corners[0].a[0])},${f(corners[0].a[1])}`;
  corners.forEach((c, i) => {
    d += ` A${f(c.r)},${f(c.r)} 0 0 ${c.sweep} ${f(c.b[0])},${f(c.b[1])}`;
    const nx = corners[(i + 1) % n];
    d += ` L${f(nx.a[0])},${f(nx.a[1])}`;
  });
  return `${d} Z`;
}

const R_CARD = 10;
const SHAPE_MONTH = roundedQuad([[16.5, 0.5], [190.6, 0.5], [134.4, 99.5], [16.5, 99.5]], R_CARD);
const SHAPE_YEAR = roundedQuad([[241.3, 0.5], [361.5, 0.5], [361.5, 99.5], [187.9, 99.5]], R_CARD);

export default function Pay({ onClose, onPaid }) {
  const { pushToast } = useApp();
  const [plans, setPlans] = useState(null);
  const [ms, setMs] = useState(null);
  const [code, setCode] = useState("month");
  const [phase, setPhase] = useState("idle"); // idle | choosing | creating | waiting | done
  const [order, setOrder] = useState(null);
  const [timedOut, setTimedOut] = useState(false);
  const [scan, setScan] = useState(""); // 平台只给二维码内容时的兜底

  const stageRef = useRef(null);
  const timerRef = useRef(0);
  const noRef = useRef("");
  const alive = useRef(true);
  const paidRef = useRef(false);

  useBackClose(true, onClose);

  // 画布 383 宽等比铺满屏幕：scale 只接受数字，CSS 里算不了，这里用 JS 设变量
  useEffect(() => {
    const fit = () => {
      const el = stageRef.current;
      if (!el) return;
      const w = document.documentElement.clientWidth || window.innerWidth;
      el.style.setProperty("--pay-s", String(w / 383));
    };
    fit();
    window.addEventListener("resize", fit);
    window.addEventListener("orientationchange", fit);
    return () => {
      window.removeEventListener("resize", fit);
      window.removeEventListener("orientationchange", fit);
    };
  }, []);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      clearInterval(timerRef.current);
    };
  }, []);

  useEffect(() => {
    let dead = false;
    payApi
      .plans()
      .then((d) => {
        if (!dead && d?.plans?.length) setPlans(d.plans);
      })
      .catch(() => {});
    payApi
      .membership()
      .then((d) => {
        if (!dead) setMs(d);
      })
      .catch(() => {});
    return () => {
      dead = true;
    };
  }, []);

  const map = (() => {
    const base = { ...FALLBACK };
    (plans || []).forEach((p) => {
      if (p?.code) base[p.code] = { ...base[p.code], ...p };
    });
    return base;
  })();

  const current = map[code] || FALLBACK.month;
  const months = Number(current.months || 1);
  const svcState = statusOf(ms);

  const settle = useCallback(
    (d) => {
      if (paidRef.current) return;
      paidRef.current = true;
      clearInterval(timerRef.current);
      setMs({ active: true, expire_at: d?.end_at || null, days_left: daysUntil(d?.end_at) });
      setPhase("done");
      onPaid?.(d);
    },
    [onPaid],
  );

  const check = useCallback(async () => {
    const no = noRef.current;
    if (!no || paidRef.current) return false;
    try {
      const d = await payApi.status(no);
      if (isPaid(d?.status)) {
        if (alive.current) settle(d);
        return true;
      }
      if (isClosed(d?.status) && alive.current) {
        clearInterval(timerRef.current);
        setPhase("idle");
        pushToast("订单已关闭，请重新下单", "err");
      }
    } catch {
      /* 网络抖动：下一轮再试 */
    }
    return false;
  }, [settle, pushToast]);

  const startPoll = useCallback(
    (no) => {
      noRef.current = no;
      paidRef.current = false;
      setTimedOut(false);
      clearInterval(timerRef.current);
      const t0 = Date.now();
      timerRef.current = setInterval(async () => {
        if (Date.now() - t0 > 180000) {
          clearInterval(timerRef.current);
          if (alive.current && !paidRef.current) setTimedOut(true);
          return;
        }
        await check();
      }, 2500);
    },
    [check],
  );

  // 从浏览器经 dormsign:// 深链回到 App 时，立刻补一次查单
  useEffect(() => {
    let sub = null;
    let dead = false;
    CapApp.addListener("appUrlOpen", ({ url }) => {
      if (String(url || "").startsWith(`${SCHEME}://`)) check();
    })
      .then((h) => (dead ? h?.remove?.() : (sub = h)))
      .catch(() => {});
    return () => {
      dead = true;
      sub?.remove?.();
    };
  }, [check]);

  // 从支付页切回来时立刻补一次查单（后台定时器会被系统降频）
  useEffect(() => {
    if (phase !== "waiting") return;
    const kick = () => {
      if (document.visibilityState === "visible") check();
    };
    document.addEventListener("visibilitychange", kick);
    window.addEventListener("focus", kick);
    let sub = null;
    let dead = false;
    CapApp.addListener("appStateChange", ({ isActive }) => {
      if (isActive) check();
    })
      .then((h) => (dead ? h?.remove() : (sub = h)))
      .catch(() => {});
    return () => {
      dead = true;
      document.removeEventListener("visibilitychange", kick);
      window.removeEventListener("focus", kick);
      sub?.remove?.();
    };
  }, [phase, check]);

  const submit = async (channel) => {
    if (phase === "creating" || phase === "waiting") return;
    setPhase("creating");
    try {
      const d = await payApi.create(code, channel);
      if (!d?.pay_url) throw new Error("未获取到支付地址");
      const kind = d.pay_kind || kindOf(d.pay_url);
      setOrder({ ...d, kind });
      noRef.current = d.out_trade_no;
      paidRef.current = false;
      setTimedOut(false);
      startPoll(d.out_trade_no);

      if (kind === "html") {
        clearInterval(timerRef.current);
        setPhase("idle");
        pushToast("支付渠道返回异常，请重新下单", "err");
        return;
      }
      if (kind === "qrcode") {
        setScan(d.pay_url);
        setPhase("waiting");
        return;
      }
      setScan("");
      setPhase("waiting");
      const opened = await openPay(d.pay_url, kind);
      if (!opened) pushToast("未能唤起支付，请点「重新打开支付页」", "err");
    } catch (e) {
      setPhase("idle");
      pushToast(e?.message || "下单失败，请稍后重试", "err");
    }
  };

  const reopen = async () => {
    if (!order?.pay_url) return;
    if (order.kind === "qrcode") {
      setScan(order.pay_url);
      return;
    }
    const ok = await openPay(order.pay_url, order.kind);
    if (!ok) pushToast("打开支付页失败", "err");
  };

  const finish = () => {
    clearInterval(timerRef.current);
    onClose?.();
  };

  const busy = phase === "creating";
  const waiting = phase === "waiting";

  return (
    <div className="paypage" role="dialog" aria-modal="true" aria-label="开通晚寝服务">
      {/* 画布 383×845 原尺寸舞台，整屏按宽度等比缩放；内部坐标全部取自画布 */}
      <div className="paystage" ref={stageRef}>
        <img className="paypage__bg" src={bgImg} alt="" aria-hidden />
        <img className="paypage__stairs" src={stairsImg} alt="" aria-hidden />
        {/* 背景装饰：146:43 / 146:41 / 146:45 / 146:47 */}
        <img className="paydec" data-k="pct-a" src={decPctA} alt="" aria-hidden />
        <img className="paydec" data-k="ring" src={decRing} alt="" aria-hidden />
        <img className="paydec" data-k="dash" src={decDash} alt="" aria-hidden />
        <img className="paydec" data-k="pct-b" src={decPctB} alt="" aria-hidden />
        <i className="paysheet" />
        <img className="paypage__dog" src={dogImg} alt="" aria-hidden />

        <button type="button" className="paypage__back" aria-label="返回" onClick={onClose}>
          <Chevron />
        </button>
        <h1 className="t cn paypage__title">开通晚寝服务</h1>

        <div className="plans">
          <svg className="plans__bg" viewBox="0 0 383 100" aria-hidden>
            <path d={SHAPE_MONTH} data-on={code === "month"} />
            <path d={SHAPE_YEAR} data-on={code === "year"} />
          </svg>

          <button
            type="button"
            className="planhit"
            style={{ left: 0, width: 191 }}
            onClick={() => setCode("month")}
            aria-pressed={code === "month"}
            aria-label="包月 2 元"
          />
          <button
            type="button"
            className="planhit"
            style={{ left: 191, width: 192 }}
            onClick={() => setCode("year")}
            aria-pressed={code === "year"}
            aria-label="包年 22 元"
          />

          <span className="t cn plans__name" data-k="month">包月</span>
          <span className="t num plans__price" data-k="month">￥{yuan(map.month.price)}</span>

          <span className="t cn plans__name" data-k="year">包年</span>
          <span className="t num plans__price" data-k="year">￥{yuan(map.year.price)}</span>
          {map.year.orig_price ? (
            <span className="t num plans__orig" data-k="year">￥{yuan(map.year.orig_price)}</span>
          ) : null}
        </div>

        <div className="svc">
          <span className="t cn svc__title">服务包含</span>
          {svcState.text ? (
            <span className="t cn svc__state" data-s={svcState.kind}>
              {svcState.text}
            </span>
          ) : null}
          <i className="svc__div" />
          {BENEFITS.map((tx, i) => (
            <div className="svcrow" key={tx} style={{ top: 54 + i * 25 }}>
              <i className="svcrow__tick">
                <IconCheck />
              </i>
              <span className="t cn svcrow__tx">{tx}</span>
            </div>
          ))}
        </div>

        <p className="t cn paypage__note">
          开通后立即生效，有效期 {months} 个月，随时可取消自动续费
        </p>

        <button type="button" className="paypage__cta" onClick={() => setPhase("choosing")} disabled={busy || waiting}>
          {busy ? "正在下单…" : waiting ? "等待支付结果…" : "确认支付"}
        </button>

        <p className="t cn paypage__terms">支付即表示同意《服务协议》与《付费规则》</p>
      </div>

      {phase === "choosing" && (
        <Sheet
          title="选择支付方式"
          desc={`${code === "year" ? "包年" : "包月"} · ￥${yuan(current.price)}`}
          onClose={() => setPhase("idle")}
        >
          <div className="paychan">
            {CHANNELS.map((c) => (
              <button key={c.key} type="button" className="paychan__item" onClick={() => submit(c.key)}>
                <span className="paychan__ico">
                  {c.key === "wxpay" ? <IconWeChat /> : <IconAlipay />}
                </span>
                <span className="t cn paychan__label">{c.label}</span>
                <span className="paychan__arrow">›</span>
              </button>
            ))}
          </div>
        </Sheet>
      )}

      {phase === "waiting" && (
        <Sheet
          title={scan ? "请扫码完成支付" : order?.kind === "scheme" ? "已唤起支付 App" : "已打开支付页面"}
          desc={
            scan
              ? `用${order?.pay_type === "alipay" ? "支付宝" : "微信"}扫一扫 · ${
                  code === "year" ? "包年" : "包月"
                } ￥${yuan(current.price)}`
              : timedOut
                ? "还未收到支付结果，可稍后刷新或重新支付"
                : "完成支付后返回，结果会自动同步"
          }
          onClose={() => setPhase("idle")}
        >
          {scan ? <div className="payqr" dangerouslySetInnerHTML={{ __html: qrSvg(scan) }} /> : null}
          <div className="paywait">
            <i className="paywait__dot" data-on={!timedOut} />
            <span className="t cn paywait__tx">
              {timedOut ? "等待超时，支付成功后也可在「我的 · 订阅管理」查看" : "正在确认支付结果…"}
            </span>
            {order?.out_trade_no ? <span className="paywait__no">{order.out_trade_no}</span> : null}
          </div>
          <div className="sheet__actions">
            <button className="sheet__btn" onClick={() => setPhase("idle")}>
              稍后查看
            </button>
            <button className="sheet__btn sheet__btn--primary" onClick={check}>
              {timedOut ? "刷新结果" : "我已完成支付"}
            </button>
          </div>
          {!scan && (
            <div className="sheet__actions">
              <button className="sheet__btn" onClick={reopen}>
                {order?.kind === "scheme" ? "再次唤起支付" : "重新打开支付页"}
              </button>
            </div>
          )}
        </Sheet>
      )}

      {phase === "done" && (
        <Sheet title="开通成功" desc="晚寝提醒已生效" onClose={finish}>
          <div className="paydone">
            <span className="paydone__badge">✓</span>
            <div className="paydone__rows">
              <div className="paydone__row">
                <span>套餐</span>
                <b>{code === "year" ? "包年" : "包月"}</b>
              </div>
              <div className="paydone__row">
                <span>有效期至</span>
                <b>{fmtDay(ms?.expire_at) || "—"}</b>
              </div>
              <div className="paydone__row">
                <span>实付</span>
                <b>￥{yuan(order?.money || current.price)}</b>
              </div>
            </div>
          </div>
          <div className="sheet__actions">
            <button className="sheet__btn sheet__btn--primary" onClick={finish}>
              完成
            </button>
          </div>
        </Sheet>
      )}
    </div>
  );
}
