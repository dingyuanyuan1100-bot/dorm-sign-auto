import { useCallback, useEffect, useState } from "react";
import { payApi } from "../api";
import { useApp } from "../state";
import { useBackClose } from "../ui/back";

function Chevron({ size = 16 }) {
  return (
    <svg width="7" height={(14 * size) / 16} viewBox="0 0 7 14" fill="none" aria-hidden>
      <path d="M6 1L1 7l5 6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

/** 列表行右侧的「可点」提示，朝右 */
function ArrowRight({ size = 14 }) {
  return (
    <svg width="7" height={(14 * size) / 16} viewBox="0 0 7 14" fill="none" aria-hidden>
      <path d="M1 1l5 6-5 6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

const pad2 = (n) => String(n).padStart(2, "0");

/** 后端统一给 "YYYY-MM-DD HH:mm:ss" 或 ISO，这里只取其日期部分 */
function dayOf(v) {
  if (!v) return "";
  const s = String(v).replace("T", " ").slice(0, 10);
  return s === "0000-00-00" ? "" : s;
}

/** 时间精确到分 */
function minuteOf(v) {
  if (!v) return "";
  const s = String(v).replace("T", " ");
  if (s.length < 16 || s.startsWith("0000")) return "";
  return s.slice(0, 16);
}

/** 服务期：只取到期日，与下单日拼成一行说明 */
function endDayOf(o) {
  return dayOf(o.end_at);
}

const STATE_TEXT = {
  0: "待支付",
  1: "已支付",
  2: "已关闭",
  3: "已退款",
};

function statusOf(o) {
  const st = Number(o.status);
  return STATE_TEXT[st] || "待支付";
}

const PAY_NAME = { wxpay: "微信支付", alipay: "支付宝" };

function payName(t) {
  return PAY_NAME[t] || "微信 / 支付宝";
}

export default function Orders({ onClose, onPay }) {
  const { pushToast } = useApp();
  const [state, setState] = useState(null);
  const [rows, setRows] = useState(null);
  const [detail, setDetail] = useState(null);
  const [closing, setClosing] = useState(false);

  // 退出：先把页面滑出去再卸载，否则「返回我的」是硬切，没有任何反馈
  const close = useCallback(() => {
    if (closing) return;
    setClosing(true);
    window.setTimeout(() => onClose?.(), 180);
  }, [closing, onClose]);

  // 去支付：同样先滑出，避免订单页瞬间消失、支付页突兀压上来
  const goPay = useCallback(() => {
    if (closing) return;
    setClosing(true);
    window.setTimeout(() => onPay?.(), 180);
  }, [closing, onPay]);

  useBackClose(true, () => {
    if (detail) return setDetail(null);
    close();
  });

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const [m, list] = await Promise.all([payApi.membership(), payApi.orders()]);
        if (!alive) return;
        setState(m || {});
        setRows(Array.isArray(list) ? list : []);
      } catch (e) {
        if (!alive) return;
        setRows([]);
        pushToast(e.message || "订单加载失败", "err");
      }
    })();
    return () => {
      alive = false;
    };
  }, [pushToast]);

  const active = !!state?.active;
  const expire = dayOf(state?.expire_at);
  const days = Number(state?.days_left || 0);

  return (
    <div className="ordpage" data-closing={closing ? "1" : "0"}>
      <div className="ordpage__bar">
        <button className="ordpage__back" type="button" aria-label="返回" onClick={close}>
          <Chevron />
        </button>
        <h1 className="t dis ordpage__title">订阅管理</h1>
      </div>

      {/* 服务状态与「订单记录」标题固定，只有列表滚动 */}
      <div className="ordpage__head">
        <section className="ordcard" data-on={active}>
          <span className="t cn ordcard__eyebrow">晚寝通服务</span>
          <span className="t cn ordcard__state" data-on={active}>
            {state ? (active ? "生效中" : "未订阅") : "···"}
          </span>
          <span className="t cn ordcard__desc">
            {active ? `有效期至 ${expire}，剩余 ${days} 天` : "开通后可自动完成晚寝签到"}
          </span>
          <button className="t cn ordcard__cta" type="button" onClick={goPay}>
            {active ? "续费" : "去开通"}
          </button>
        </section>

        <h2 className="t cn ordpage__sub">订单记录</h2>
      </div>

      <div className="ordpage__scroll">
        {rows === null ? (
          <div className="ordempty t cn">加载中</div>
        ) : rows.length === 0 ? (
          <div className="ordempty t cn">还没有订单</div>
        ) : (
          <div className="ordlist">
            {rows.map((o, i) => {
              const st = Number(o.status);
              return (
                <button
                  className="ordrow"
                  key={o.out_trade_no}
                  type="button"
                  style={{ animationDelay: `${60 + i * 45}ms` }}
                  onClick={() => setDetail(o)}
                  aria-label={`${o.name || "晚寝通"} ${o.money} 元 ${statusOf(o)}，查看详情`}
                >
                  <span className="t cn ordrow__name">{o.name || "晚寝通"}</span>
                  <span className="t num ordrow__money">￥{o.money}</span>
                  <span className="t cn ordrow__time">
                    {dayOf(o.created_at)} 下单
                    {endDayOf(o) ? ` · 服务至 ${endDayOf(o)}` : ""}
                  </span>
                  <span className="t cn ordrow__badge" data-st={st}>
                    {statusOf(o)}
                  </span>
                  <i className="ordrow__go" aria-hidden="true">
                    <ArrowRight />
                  </i>
                </button>
              );
            })}
          </div>
        )}

        <p className="t cn ordpage__note">
          订单与支付由微信，支付宝商家支付渠道完成，如有疑问请通过「意见反馈」联系 或QQ 3438637425 。
        </p>
      </div>

      {detail && (
        <>
          <div className="orddet__veil" onClick={() => setDetail(null)} />
          <section className="orddet" role="dialog" aria-modal="true" aria-label="订单详情">
            <span className="orddet__grab" aria-hidden="true" />
            <h2 className="t cn orddet__title">订单详情</h2>
            <span className="orddet__pill" data-st={Number(detail.status)}>
              {statusOf(detail)}
            </span>

            <div className="orddet__money">
              <span className="t num orddet__amount">￥{detail.money}</span>
              <span className="t cn orddet__plan">{detail.name || "晚寝通"}</span>
            </div>

            <div className="orddet__list">
              <div className="orddet__row">
                <span className="t cn orddet__k">订单号</span>
                <span className="t num orddet__v">{detail.out_trade_no || "—"}</span>
              </div>
              <div className="orddet__row">
                <span className="t cn orddet__k">支付方式</span>
                <span className="t cn orddet__v">{payName(detail.pay_type)}</span>
              </div>
              <div className="orddet__row">
                <span className="t cn orddet__k">下单时间</span>
                <span className="t num orddet__v">{minuteOf(detail.created_at) || "—"}</span>
              </div>
              <div className="orddet__row">
                <span className="t cn orddet__k">支付时间</span>
                <span className="t num orddet__v">{minuteOf(detail.paid_at) || "—"}</span>
              </div>
              <div className="orddet__row">
                <span className="t cn orddet__k">服务到期</span>
                <span className="t num orddet__v">{minuteOf(detail.end_at) || "—"}</span>
              </div>
              {detail.trade_no ? (
                <div className="orddet__row">
                  <span className="t cn orddet__k">渠道单号</span>
                  <span className="t num orddet__v">{detail.trade_no}</span>
                </div>
              ) : null}
            </div>

            <button className="orddet__ok" type="button" onClick={() => setDetail(null)}>
              知道了
            </button>
          </section>
        </>
      )}
    </div>
  );
}
