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

/* 晚寝通入口图标：与画布「学习通」同规格的线描图标（2px 圆头，22 网格） */
function IconMoon() {
  return (
    <svg width="22" height="22" viewBox="0 0 24 24" fill="none" aria-hidden>
      <path
        d="M20.3 13.6A8 8 0 1 1 10.4 3.7a6.4 6.4 0 0 0 9.9 9.9Z"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path d="M17.4 3.2l.7 1.9 1.9.7-1.9.7-.7 1.9-.7-1.9-1.9-.7 1.9-.7.7-1.9Z" fill="currentColor" />
    </svg>
  );
}

/* 学习通入口图标：翻开的书 */
function IconBook() {
  return (
    <svg width="22" height="22" viewBox="0 0 24 24" fill="none" aria-hidden>
      <path
        d="M12 5.6C10.2 4.3 7.6 3.9 4.5 3.9v13.5c3.1 0 5.7.4 7.5 1.7 1.8-1.3 4.4-1.7 7.5-1.7V3.9c-3.1 0-5.7.4-7.5 1.7Z"
        stroke="currentColor"
        strokeWidth="2.2"
        strokeLinejoin="round"
      />
      <path d="M12 5.6v13.5" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" />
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
              <IconMoon />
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
