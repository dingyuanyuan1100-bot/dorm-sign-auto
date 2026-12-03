import { useEffect, useRef, useState } from "react";
import { useApp } from "../state";
import { payApi } from "../api";
import { Sheet } from "../ui/Chrome";
import { BindForm } from "../ui/DormBind";
import { PinAvatarLg } from "../ui/Icons";
import { APP_VERSION } from "../version";

// 几何取自画布「06 我的」(26:279)：
// 标题 96 / 账户卡 140 / 学习通卡 252 / 列表卡 360（六行 21·85·149·213·277·341，分割线 62·126·190·254·318）/ 退出 824。
// 「订阅管理」是本版新增入口（146:190），点开即支付页。
const ROWS = [
  { key: "account", label: "账号", top: 21 },
  { key: "sub", label: "订阅管理", top: 85 },
  { key: "feedback", label: "意见反馈", top: 149 },
  { key: "security", label: "安全与隐私", top: 213 },
  { key: "logs", label: "日志", top: 277 },
  { key: "about", label: "关于", top: 341 },
];

const DIVIDERS = [62, 126, 190, 254, 318];

/* 晚寝通入口图标：日历 + 对勾，直接取自画布 148:1（18×18，描边 1.65，#1A1A1A） */
function IconSign() {
  return (
    <svg width="18" height="18" viewBox="0 0 18.1198 18.1198" fill="none" aria-hidden>
      <rect
        transform="matrix(0.999978 -0.00667687 0.00667687 0.999978 2.27499 3.85508)"
        width="13.5"
        height="12"
        rx="1.875"
        ry="1.875"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.65"
      />
      <rect
        transform="matrix(0.999978 -0.00667687 0.00667687 0.999978 2.30003 7.60499)"
        y="-0.825"
        width="13.5"
        height="1.65"
        fill="currentColor"
      />
      <path
        transform="matrix(0.999978 -0.00667687 0.00667687 0.999978 6.01489 2.33007)"
        d="M0.825 0L0.825 3Q0.835 3.3458 0.5834 3.5834Q0.3458 3.835 0 3.825Q-0.3458 3.835 -0.5834 3.5834Q-0.835 3.3458 -0.825 3L-0.825 0Q-0.835 -0.3458 -0.5834 -0.5834Q-0.3458 -0.835 0 -0.825Q0.3458 -0.835 0.5834 -0.5834Q0.835 -0.3458 0.825 0ZM6.825 0L6.825 3Q6.835 3.3458 6.5834 3.5834Q6.3458 3.835 6 3.825Q5.6542 3.835 5.4166 3.5834Q5.165 3.3458 5.175 3L5.175 0Q5.165 -0.3458 5.4166 -0.5834Q5.6542 -0.835 6 -0.825Q6.3458 -0.835 6.5834 -0.5834Q6.835 -0.3458 6.825 0Z"
        fill="currentColor"
      />
      <path
        transform="matrix(0.999978 -0.00667687 0.00667687 0.999978 6.81495 9.8249)"
        d="M0.5834 0.9166L1.5 1.8333L3.9166 -0.5834Q4.1542 -0.835 4.5 -0.825Q4.8458 -0.835 5.0834 -0.5834Q5.335 -0.3458 5.325 0Q5.335 0.3458 5.0834 0.5834L2.0834 3.5834Q1.8458 3.835 1.5 3.825Q1.1542 3.835 0.9166 3.5834L-0.5834 2.0834Q-0.835 1.8458 -0.825 1.5Q-0.835 1.1542 -0.5834 0.9166Q-0.3458 0.665 0 0.675Q0.3458 0.665 0.5834 0.9166Z"
        fill="currentColor"
      />
    </svg>
  );
}

/* 学习通入口图标：翻开的书，取自画布 146:7（18×18） */
function IconBook() {
  return (
    <svg width="18" height="18" viewBox="0 0 18.1774 18.1471" fill="none" aria-hidden>
      <path
        transform="matrix(0.999978 -0.00666574 0.00668802 0.999978 2.2772 3.10978)"
        d="M0 -0.825Q4.5146 -0.825 6.7715 0.5126Q9.0283 -0.825 13.5429 -0.825Q13.8888 -0.835 14.1263 -0.5834Q14.3779 -0.3458 14.3679 0L14.3679 10.5158Q14.3779 10.8617 14.1263 11.0992Q13.8888 11.3508 13.5429 11.3408Q9.0525 11.3408 7.2659 12.6785Q7.0476 12.8475 6.7715 12.8431Q6.4954 12.8475 6.277 12.6785Q4.4905 11.3408 0 11.3408Q-0.3458 11.3508 -0.5834 11.0992Q-0.835 10.8617 -0.825 10.5158L-0.825 0Q-0.835 -0.3458 -0.5834 -0.5834Q-0.3458 -0.835 0 -0.825ZM0.825 9.7025Q4.7258 9.816 6.7715 11.0284Q8.8172 9.816 12.7179 9.7025L12.7179 0.837Q8.8835 0.9515 7.2659 2.1627Q7.0476 2.3317 6.7715 2.3273Q6.4954 2.3317 6.277 2.1627Q4.6594 0.9515 0.825 0.837L0.825 9.7025Z"
        fill="currentColor"
      />
      <rect
        transform="matrix(0.999978 -0.00666574 0.00668802 0.999978 9.05856 4.56687)"
        x="-0.825"
        width="1.65"
        height="10.5158"
        fill="currentColor"
      />
    </svg>
  );
}

/** 订阅状态：未订阅 / 剩余 N 天 / 已过期 */
function subText(m) {
  if (!m) return "";
  const days = Number(m.days_left || 0);
  if (m.active) return days > 0 ? `剩余 ${days} 天` : "今日到期";
  const exp = String(m.expire_at || "").slice(0, 10);
  const t = exp && exp !== "0000-00-00" ? new Date(exp.replace(/-/g, "/")).getTime() : 0;
  if (t && t < Date.now()) return "已过期";
  return "未订阅";
}

export default function Me({ go, onLogout, onFeedback, onPay, onOrders, payNonce }) {
  const { session, dorm, bindDorm, unbindDorm, pushToast, refresh, checkUpdate, checkingUpdate } = useApp();
  const [sheet, setSheet] = useState(null);
  const [bind, setBind] = useState({ sid: session?.studentId || "", pwd: "", nick: "" });
  const [busy, setBusy] = useState(false);
  const [member, setMember] = useState(null);
  const bodyRef = useRef(null);

  // 列表滚起来后，头部下沿给一道渐隐，告诉用户「上面是钉住的」
  const onBodyScroll = () => {
    const el = bodyRef.current;
    const root = el?.parentElement;
    if (!el || !root) return;
    root.style.setProperty("--me-veil", el.scrollTop > 3 ? "1" : "0");
  };

  // 支付页关掉 / 支付成功后 App 会递增 payNonce，这里重新拉一次会员状态
  useEffect(() => {
    let alive = true;
    payApi
      .membership()
      .then((m) => {
        if (alive) setMember(m || null);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [payNonce]);

  const bound = !!dorm;
  const sid = dorm?.student_id || "未绑定";

  const nick = (dorm?.nickname || "").trim();
  const displayName = nick || session?.username || "未登录";

  const sub = subText(member);

  // 画布「06 我的」除「账号」外都只有一个右箭头；订阅管理要把状态带出来
  const values = {
    account: bound ? "已绑定 ›" : "去绑定 ›",
    sub: sub ? `${sub} ›` : "›",
    security: "›",
    logs: "›",
    feedback: "›",
    about: "›",
  };

  const handleBind = async () => {
    const s = bind.sid.trim();
    if (!/^[A-Za-z0-9]{4,32}$/.test(s)) return pushToast("学号需为 4-32 位字母数字", "err");
    if (bind.pwd.length < 6) return pushToast("晚寝密码至少 6 位", "err");
    setBusy(true);
    try {
      await bindDorm(s, bind.pwd, bind.nick.trim());
      setSheet(null);
      setBind({ sid: s, pwd: "", nick: "" });
      pushToast("晚寝账号已绑定");
    } catch (e) {
      pushToast(e.message || "绑定失败", "err");
    } finally {
      setBusy(false);
    }
  };

  const handleUnbind = async () => {
    setBusy(true);
    try {
      await unbindDorm();
      setSheet(null);
      pushToast("已解绑晚寝账号", "err");
    } catch (e) {
      pushToast(e.message || "解绑失败", "err");
    } finally {
      setBusy(false);
    }
  };

  const onRow = (key) => {
    if (key === "logs") return go("logs");
    if (key === "feedback") return onFeedback?.();
    if (key === "sub") return onOrders?.();
    setSheet(key === "account" ? "dorm" : key);
  };

  return (
    <>
      <div className="mepage">
        {/* 头部（标题 / 账户卡 / 两个入口）固定，不参与滚动 */}
        <div className="mehead">
          <h1 className="t dis page-title">我的</h1>

          <div className="account">
            <span className="account__avatar">
              <PinAvatarLg />
            </span>
            <span className={`t account__name ${nick ? "cn" : "num"}`}>{displayName}</span>
            <span className="t num account__sid">{sid}</span>
            <span className="account__badge" data-on={bound}>
              {bound ? "已绑定" : "未绑定"}
            </span>
          </div>

          {/* 晚寝通：开通/续费晚寝服务；学习通：暂未开放 */}
          <button
            className="bookcard"
            data-k="night"
            type="button"
            onClick={() => onPay?.()}
          >
            <span className="bookcard__ico">
              <IconSign />
            </span>
            <span className="t cn bookcard__label">晚寝通</span>
          </button>

          <button
            className="bookcard"
            data-k="study"
            type="button"
            onClick={() => pushToast("学习通功能开发中")}
          >
            <span className="bookcard__ico">
              <IconBook />
            </span>
            <span className="t cn bookcard__label">学习通</span>
          </button>
        </div>

        {/* 主体（列表卡 / 退出登录）单独滚动 */}
        <div className="mebody" ref={bodyRef} onScroll={onBodyScroll}>
          <div className="mebody__col">
            <div className="listcard" data-rows={ROWS.length}>
              {ROWS.map((r) => (
                <div key={r.key} className="listrow" data-key={r.key}>
                  <span className="t cn listrow__label" style={{ top: r.top }}>
                    {r.label}
                  </span>
                  <button
                    className="t cn r listrow__value"
                    style={{ top: r.top + 2 }}
                    onClick={() => onRow(r.key)}
                  >
                    {values[r.key]}
                  </button>
                </div>
              ))}
              {DIVIDERS.map((t) => (
                <i key={t} className="listcard__div" style={{ top: t }} />
              ))}
            </div>

            <button className="logout" onClick={() => setSheet("logout")}>
              退出登录
            </button>
          </div>
        </div>
      </div>

      {sheet === "logout" && (
        <Sheet title="退出登录" desc="退出后需重新输入账号密码" onClose={() => setSheet(null)}>
          <div className="sheet__hint">
            退出后本机不再保留登录态，已创建的签到任务仍会在服务端按计划执行。
          </div>
          <div className="sheet__actions">
            <button className="sheet__btn" onClick={() => setSheet(null)}>
              取消
            </button>
            <button
              className="sheet__btn sheet__btn--danger"
              onClick={async () => {
                setSheet(null);
                await onLogout?.();
              }}
            >
              确认退出
            </button>
          </div>
        </Sheet>
      )}

      {sheet === "dorm" && (
        <Sheet
          title={bound ? "晚寝账号已绑定" : "绑定晚寝账号"}
          onClose={() => setSheet(null)}
        >
          {bound ? (
            <>
              <div className="detail">
                <div className="detail__row">
                  <span>学号</span>
                  <b>{dorm?.student_id}</b>
                </div>
                <div className="detail__row">
                  <span>昵称</span>
                  <b>{dorm?.nickname || "未设置"}</b>
                </div>
                <div className="detail__row">
                  <span>绑定时间</span>
                  <b>{dorm?.created_at || "—"}</b>
                </div>
              </div>
              <div className="sheet__actions">
                <button className="sheet__btn sheet__btn--danger" onClick={handleUnbind} disabled={busy}>
                  解绑
                </button>
                <button
                  className="sheet__btn sheet__btn--primary"
                  onClick={() => {
                    setBind({ sid: session?.studentId || "", pwd: "", nick: "" });
                    setSheet("dormRebind");
                  }}
                >
                  重新绑定
                </button>
              </div>
            </>
          ) : (
            <BindForm bind={bind} setBind={setBind} busy={busy} onSubmit={handleBind} onCancel={() => setSheet(null)} />
          )}
        </Sheet>
      )}

      {sheet === "dormRebind" && (
        <Sheet title="重新绑定晚寝账号" onClose={() => setSheet(null)}>
          <BindForm bind={bind} setBind={setBind} busy={busy} onSubmit={handleBind} onCancel={() => setSheet(null)} />
        </Sheet>
      )}

      {sheet === "security" && (
        <Sheet title="安全与隐私" desc="本地与服务端的凭据处理方式" onClose={() => setSheet(null)}>
          <div className="detail">
            <div className="detail__row">
              <span>登录态</span>
              <b>JWT，30 天有效</b>
            </div>
            <div className="detail__row">
              <span>密码存储</span>
              <b>Argon2id 哈希</b>
            </div>
            <div className="detail__row">
              <span>晚寝密码</span>
              <b>AES-256-GCM 加密</b>
            </div>
          </div>
          <div className="sheet__actions">
            <button className="sheet__btn" onClick={() => setSheet(null)}>
              关闭
            </button>
            <button
              className="sheet__btn sheet__btn--primary"
              onClick={() => {
                refresh("all");
                pushToast("已重新同步");
              }}
            >
              重新同步数据
            </button>
          </div>
        </Sheet>
      )}

      {sheet === "about" && (
        <Sheet title="关于" desc="晚寝自动签到 · 客户端" onClose={() => setSheet(null)}>
          <div className="detail">
            <div className="detail__row">
              <span>版本</span>
              <b>v{APP_VERSION}</b>
            </div>
            <div className="detail__row">
              <span>调度器</span>
              <b>由服务端按秒扫描执行</b>
            </div>
            <div className="detail__row">
              <span>提示</span>
              <b>签到结果以学校系统为准</b>
            </div>
          </div>
          <div className="sheet__actions">
            <button
              className="sheet__btn"
              disabled={checkingUpdate}
              onClick={async () => {

                const latest = await checkUpdate({ auto: false });
                if (latest) setSheet(null);
              }}
            >
              {checkingUpdate ? "检查中…" : "检查更新"}
            </button>
            <button className="sheet__btn sheet__btn--primary" onClick={() => setSheet(null)}>
              知道了
            </button>
          </div>
        </Sheet>
      )}
    </>
  );
}
