# 支付模块交接文档（订阅支付 · 易支付 V2）

> 交接对象：接手「晚寝提醒」订阅支付维护的人
> 数据快照时间：**2026-12-15 11:20（北京时间）**，取自线上 `/www/wwwroot/dorm-sign-auto/data/dorm_sign.db`
> 代码基线：`Cogmint/dorm-sign`（私有）/ `dingyuanyuan1100-bot/dorm-sign-auto`（公开镜像），线上 App 版本 `2.0.25`（versionCode 70）

---

## 0. 30 秒速览

| 维度 | 结论 |
|---|---|
| 商业模式 | 签到付费墙：不订阅就不能「执行签到」（手动立即签到 + 自动调度），其余功能全部免费 |
| 定价 | 包月 **￥2.00**（1 个月）、包年 **￥22.00**（12 个月，原价 ￥24.00） |
| 支付通道 | 易支付 V2（`https://www.ezfp.cn`），商户号 `pid=9103`，RSA-SHA256 签名，**密钥只在服务端 `.env`** |
| 后端形态 | FastAPI + SQLite（`data/dorm_sign.db`），systemd 服务 `dorm-sign-auto`，uvicorn `:8805`，nginx 反代 `/api/` |
| 会员判定 | 不存 users 列，实时由 `pay_orders` 中 `status=1` 的最大 `end_at` 推导 |
| 上线时间 | 支付 2026-12-03 22:34 首单；付费墙 **2026-12-07 15:30** 开始强校验 |
| 线上累计 | 416 单：已支付 **360 单 / ￥960.00**（含 10 张 0 元赠送单）、已关闭 54、已退款 1、待支付 1；去重付费用户 **355 人** |
| 最大风险 | **易支付侧 IP 风控**（12-03 22:12 已被拉黑过一次）。日常维护禁止对网关做真实下单/查单/关单压测 |
| 退款 | **无线上自动退款接口**。退款 = 在商户后台人工操作 + 把本地订单 `status` 改 3（见 §11.5） |

---

## 1. 业务口径

### 1.1 套餐（`app/services/plans.py`）

| code | name | months | price | orig_price | badge |
|---|---|---|---|---|---|
| `month` | 晚寝提醒 · 包月 | 1 | 2.00 | — | — |
| `year` | 晚寝提醒 · 包年 | 12 | 22.00 | 24.00 | 推荐 |

- 价格**双重来源**：`plans.py::DEFAULT_PLANS` 默认值 + `.env` 的 `EZFP_PLANS`（JSON）覆盖。线上 `.env` 已写：
  `EZFP_PLANS={"month":{"price":"2.00","orig_price":""},"year":{"price":"22.00","orig_price":"24.00"}}`
- 改价只改 `.env` 的 `EZFP_PLANS` 并重启服务即可，**不用发版**；但 `DEFAULT_PLANS` 是兜底，漏配配置时会回落到默认值，两处应保持一致。
- 新增套餐（如季度）需要同时改五处：`DEFAULT_PLANS`、`.env EZFP_PLANS`、前端 `Pay.jsx` 的 `PLANS`/`FALLBACK`/价格卡几何、`docs` 文案。当前设计稿只有两张价格卡，新套餐需重做版式。

### 1.2 付费墙（`app/services/paywall.py`）

- 只拦两处，均在服务端：
  1. 手动「立即签到」：`POST /api/schedules/{sid}/run` → `app/api/v1/schedule.py:130`，被拦返回 **HTTP 402**，`data={"code":"PAYWALL","msg":"晚寝提醒订阅已到期，开通后可继续签到","paywall":{…},"membership":{…}}`
  2. 自动调度：`services/scheduler.py:105-116`。到期用户不执行，写一条失败日志「订阅已到期，未执行签到」（`detail=auto`，计入 `auto_done_today`，每天只记一条），并更新任务 `last_status=failed`。
- 不拦的：任务增删改查、位置库、签到日志、意见反馈、支付接口本身、登录注册 —— 未订阅用户日常功能完全不受影响。
- 开关（`.env`，改完 `systemctl restart dorm-sign-auto`）：
  - `PAYWALL_ENABLED=true|false` —— 总闸
  - `PAYWALL_START_AT=2026-12-07T15:30:00` —— 到点前一律放行；线上值已过点，`/api/pay/paywall` 现在返回 `enabled=true, enforced=true, seconds_left=0`
  - 想要「临时全免费」：把 `PAYWALL_ENABLED` 改 `false`；想「重新给缓冲期」：把 `PAYWALL_START_AT` 改到未来时间。**都不需要发 APK**。
- 客户端表现：`Home.jsx:216` / `Tasks.jsx:55` 捕获 `e.status === 402` → toast「晚寝提醒订阅已到期，开通后可继续签到」+「去开通」按钮打开支付页。

### 1.3 有效期规则（`app/services/subscription.py`）

- 首次开通：从当前时间起算 N 个月。
- 续费：从「原到期时间」顺延（不吞掉剩余天数）；已过期则从当下起算。
- 月末对齐：1/31 + 1 个月 → 2/28（`add_months`）。
- 时区：`Asia/Shanghai`，时间字段为 `String(19)` 格式 `YYYY-MM-DD HH:MM:SS`。
- 会员状态唯一来源：`SELECT MAX(end_at) FROM pay_orders WHERE user_id=? AND status=1 AND end_at IS NOT NULL`（`crud/pay_order.py::max_end_at`）。

---

## 2. 架构与数据流

```
┌────────────┐  ① POST /api/pay/create (Bearer token)   ┌────────────────────┐
│  App       │ ─────────────────────────────────────────▶│ FastAPI :8805      │
│ Pay.jsx    │ ◀──────────────────────────────────────── │ api/v1/pay.py      │
│ (Capacitor)│   {out_trade_no, pay_url, pay_kind, …}    │  └ services/ezfp.py│
└─────┬──────┘                                           └─────┬──────────────┘
      │ ② 系统浏览器/scheme 打开 pay_url                       │ ③ 统一下单 /api/pay/create
      ▼                                                        ▼
┌────────────────┐   ④ 用户付款（微信 H5 / 支付宝 WAP）  ┌──────────────┐
│ 易支付收银台    │ ────────────────────────────────────▶ │  ezfp.cn 平台 │
└────────────────┘                                       └──────┬───────┘
      │ ⑤ 同步跳转 return_url（浏览器）                         │ ⑥ 异步通知 notify_url（GET/POST）
      ▼                                                        ▼
 GET /api/pay/return?out_trade_no=…   ── 页面自动 dormsign:// ──▶ 回 App
 GET|POST /api/pay/notify  ── RSA 验签 ──▶ 置已支付 + 写 end_at ──▶ 回纯文本 "success"
      ▲
      │ ⑦ App 每 2.5s 轮询 GET /api/pay/status/{no}；切回前台立即补查；
      │    pending 且创建 ≥3s 且距上次查单 ≥15s 才向平台 /api/pay/query 兜底
```

- 所有金额以「分」存 `amount_cents`（整数），协议层字符串两位小数。
- 订单号：`DS` + `YYYYMMDDHHMMSS` + 4 位随机（共 20 位），见 `pay.py::_new_out_trade_no`。
- 通知与查单**双通道**：通知丢失也能靠轮询 + 平台查单兜底；通知先到则轮询立刻看到已支付。

---

## 3. 代码地图

### 3.1 后端（`dorm-sign-auto/`）

| 文件 | 职责 | 关键点 |
|---|---|---|
| `app/api/v1/pay.py` | 路由层，全部支付接口 | `_activate`(L88) 置已支付+顺延到期；`_kind_of`(L110) 按 pay_info 推断形态；`_payload`(L133) 出参；`_sync_from_platform`(L152) 查单兜底+节流；`_notify_params`(L282) 兼容 query/form/JSON 三种通知投递 |
| `app/services/ezfp.py` | 易支付 V2 协议客户端（不落库） | `sign/verify` RSA-SHA256 PKCS1v15；`_post` 统一加 pid/timestamp/sign_type/sign；`_public_ip`(L147) 过滤内网 IP；`create_payment`/`close_payment`/`query_payment` |
| `app/services/plans.py` | 套餐与定价 | `DEFAULT_PLANS` + `.env EZFP_PLANS` 覆盖；金额量化两位 |
| `app/services/subscription.py` | 有效期纯函数 | `add_months`/`next_end_at`/`membership_state`/`yuan` |
| `app/services/paywall.py` | 付费墙判定 | `enforced()`/`info()`/`membership_of()`/`blocked()` |
| `app/models/pay_order.py` | 订单 ORM | 表 `pay_orders`；状态常量 `0/1/2/3` |
| `app/crud/pay_order.py` | 订单查询 | `max_end_at`、`latest`（`_UNSET` 哨兵）、`latest_pending`、`close_pending`（本地关单，不打平台） |
| `app/schemas/pay.py` | 入参 | `PayCreateIn{plan, type?}` |
| `app/core/config.py` | 配置 | 第 80-119 行全部 `PAYWALL_*` / `EZFP_*` / `APP_SCHEME` / `ANDROID_PACKAGE` |
| `app/api/v1/schedule.py:130` | 付费墙拦截点 1 | 402 + `data.code=PAYWALL` |
| `app/services/scheduler.py:95-116, 261` | 付费墙拦截点 2 | `_scan` 预取 active；`_record_blocked` 写说明日志 |
| `verify_pay.py` | 离线自测（**65 项**） | 不触网：会员期/签名/下单-通知-状态全链路/mock 平台 |

### 3.2 前端（`dorm-app/`）

| 文件 | 职责 |
|---|---|
| `src/screens/Pay.jsx`（604 行） | 支付页整页浮层：套餐选择 → 选渠道 → 建单 → 打开支付 → 2.5s 轮询（最长 180s）→ 成功态；二维码兜底（`qrcode-generator` 内联 SVG） |
| `src/api.js:352-358` | `payApi.plans/membership/create/status/orders`；`create` 超时 45s，其余默认 |
| `src/App.jsx:613-…`、`920-935` | `payOpen/payFromOrders/payNonce` 状态与 `<Pay>` 挂载；支付成功 `onPaid` 后刷新「我的」会员状态 |
| `src/screens/Home.jsx:216`、`Tasks.jsx:55` | 402 → toast +「去开通」跳支付页 |
| `android/app/src/main/AndroidManifest.xml:30` | MainActivity 的 `dormsign://` VIEW intent-filter（`singleTask`/`onNewIntent`），承载支付完深链回落 |
| `src/assets/pay-*.webp` | 支付页视觉素材（来自设计稿画布 146:39 等） |

页面几何与交互严格对齐设计稿画布 `146:191`（383×845）：横向按屏宽等比缩放（`--pay-s = 屏宽/383`），纵向用画布原值。

---

## 4. 配置与密钥（`.env`，位于 `/www/wwwroot/dorm-sign-auto/.env`，不入库）

| 键 | 线上值 | 说明 |
|---|---|---|
| `EZFP_ENABLED` | `true` | 总闸；`false` 时 `/create` 返回 503「支付通道暂未开启」 |
| `EZFP_GATEWAY` | `https://www.ezfp.cn` | 网关根地址 |
| `EZFP_PID` | `9103`（已脱敏） | 商户号，通知会校验 `pid` 一致 |
| `EZFP_PRIVATE_KEY` | 已配置（不入文档） | **商户私钥** PKCS#8 base64（可带 PEM 头），仅用于请求签名 |
| `EZFP_PLATFORM_PUBLIC_KEY` | 已配置（不入文档） | **平台公钥**，用于通知/接口返回验签 |
| `EZFP_NOTIFY_URL` | `https://www.wuxianshitu.icu/api/pay/notify` | 异步通知地址 |
| `EZFP_RETURN_URL` | `https://www.wuxianshitu.icu/api/pay/return` | 浏览器回落页 |
| `EZFP_PLANS` | `{"month":{"price":"2.00","orig_price":""},"year":{"price":"22.00","orig_price":"24.00"}}` | 覆盖套餐价格 |
| `EZFP_CLIENT_IP_FALLBACK` | `175.24.230.58` | 仅当请求 IP 为内网/回环时兜底传给网关（正常公网 IP 优先） |
| `EZFP_ORDER_REUSE_SECONDS` | 未写，默认 `600` | 同用户同套餐同渠道未支付订单复用窗口 |
| `EZFP_ORDER_MIN_GAP_SECONDS` | 未写，默认 `15` | 建单失败后同套餐同渠道退避窗口（429） |
| `EZFP_QUERY_MIN_GAP_SECONDS` | 未写，默认 `15` | 单笔订单向平台查单的最小间隔 |
| `EZFP_METHOD` | 未写，默认 `jump` | 下单 method，固定用 jump（原因见 `pay.py` 模块头注释） |
| `EZFP_TIMEOUT` | 未写，默认 `15` | 网关请求超时（秒） |
| `PAYWALL_ENABLED` | `true` | 付费墙总闸 |
| `PAYWALL_START_AT` | `2026-12-07T15:30:00` | 付费墙生效时间 |
| `APP_SCHEME` | `dormsign` | `/return` 深链 scheme（须与 AndroidManifest 一致） |
| `ANDROID_PACKAGE` | `top.domye.dorm` | `/return` intent:// 的 package |

`.env.example`（第 38-50 行）有同名键的空白/占位版本，可用于新环境初始化。

**密钥保管交接**：商户后台（www.ezfp.cn）登录账号、商户私钥、平台公钥，以及服务器 root 密码，均需原负责人交给接手人；接手人应第一时间**重新生成一对商户密钥**并在商户后台更新，再写回 `.env` 重启（步骤见 §11.6）。

---

## 5. 数据模型

### 5.1 表 `pay_orders`（`app/models/pay_order.py`；`BaseModel` 提供 `id/created_at/updated_at`）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | bigint PK 自增 | 本地主键 |
| `out_trade_no` | varchar(64) UNIQUE | 商户订单号 `DS`+14位时间+4位随机 |
| `trade_no` | varchar(64) INDEX NULL | 平台订单号（支付/查单后回填） |
| `user_id` | int INDEX | 下单用户 |
| `plan_code` | varchar(16) | `month` / `year` |
| `plan_months` | int | 计入会员的月数（赠送单为 11988 等特殊值） |
| `name` | varchar(128) | 商品名 |
| `amount_cents` | int | 金额（分） |
| `pay_type` | varchar(16) | `wxpay` / `alipay` / `admin`（后台发放单） |
| `status` | tinyint INDEX | **0 待支付 / 1 已支付 / 2 已关闭 / 3 已退款** |
| `clientip` | varchar(64) | 下单 IP（传给网关） |
| `pay_url` | text | 网关返回的 `pay_info`（跳转地址/二维码串/scheme） |
| `notify_raw` | text | 异步通知原文（截断 4000 字符，排障用） |
| `paid_at` | varchar(19) | 支付时间 |
| `end_at` | varchar(19) | 本单生效后的会员到期时间（已支付才有） |

### 5.2 状态机

```
create ──▶ 0 待支付 ──(notify/查单 status=1)──▶ 1 已支付
              │
              ├──(用户换套餐/超复用窗口/同用户新单)──▶ 2 已关闭（本地关，不打平台）
              ├──(网关建单失败)──▶ 2 已关闭（无 pay_url，触发 15s 退避）
              └──(人工退款)──▶ 3 已退款
```

- 已支付幂等：`_activate` 见 `status==1` 直接返回；notify 对已支付单直接回 `success`。
- 状态 3 不影响存量数据，但 `max_end_at` 只统计 `status=1`，**退款单会立刻从其到期计算中剔除**。

---

## 6. 接口清单（均在 `/api/pay` 前缀下，`pay.py`）

统一响应 `{success, msg, data}`（`app/api/common.py`）。除 `plans`/`notify`/`return`/`paywall` 外都需 `Authorization: Bearer <token>`。

| 方法 | 路径 | 鉴权 | 入参 | 返回 `data` | 失败码 |
|---|---|---|---|---|---|
| GET | `/plans` | 否 | — | `{enabled, plans:[{code,name,months,price,orig_price,badge}]}` | — |
| POST | `/create` | 是 | `{plan, type?}`，`type ∈ {alipay, wxpay}` | `_payload`：`out_trade_no, trade_no, plan, name, money, status, pay_url, pay_type, pay_kind, created_at, paid_at, end_at` | 503 通道未开；404 套餐不存在；400 渠道不支持；429「操作过于频繁，请 N 秒后再试」；502 网关失败（`msg` 为网关原话） |
| GET/POST | `/notify` | 否（**RSA 验签**） | query / form / JSON 均可 | 纯文本 `success` 或 `fail` | 400 验签失败/金额不符/状态非成功；404 订单不存在；200 幂等 |
| GET | `/return?out_trade_no=` | 否 | 订单号 | HTML 回落页（自动 `intent://` + `dormsign://` 回 App，900ms 后尝试；失败可点按钮） | — |
| GET | `/status/{out_trade_no}` | 是（且必须本人订单） | — | `_payload`（含 `pay_kind`） | 404 不存在/非本人；pending 时可能触发一次平台查单（有 15s 节流） |
| GET | `/membership` | 是 | — | `{active, expire_at, days_left, paywall:{enabled,start_at,enforced,seconds_left}}` | — |
| GET | `/paywall` | 否（无用户数据） | — | `{enabled, start_at, enforced, seconds_left}` | — |
| GET | `/orders` | 是 | — | 最近 20 条 `_payload` 列表 | — |

`pay_kind` 取值：`jump`（H5 收银台地址，浏览器打开）、`scheme`（`weixin://`/`alipays://` 直唤，要求带 host）、`qrcode`（二维码内容或兜底）、`html`（异常，前端提示重新下单）。

---

## 7. 核心时序与防刷设计（`pay.py::create_pay`）

1. 校验通道开启、套餐存在、渠道合法（空 = 走平台聚合收银台）。
2. **复用未支付单**：查该用户最近一条 `status=0` 订单；若同套餐同渠道同金额且 ≤ `EZFP_ORDER_REUSE_SECONDS`(600s) 且已有 `pay_url` → 直接返回原单（`msg=已复用未支付订单`），不向平台建单。
3. 不可复用的 pending → 本地 `close_pending` 全部置 2（**不发平台关单**，避免多打接口）。
4. **失败退避**：若最近一条同套餐同渠道订单是「关闭且无 pay_url」（即建单失败），距其不足 `EZFP_ORDER_MIN_GAP_SECONDS`(15s) → 429 并给出剩余秒数。正常切换套餐/渠道不受影响。
5. 落库（0 待支付）→ 线程池调 `ezfp.create_payment(method=jump, device=mobile, type=渠道, clientip=公网IP, param=uid)`。
6. 成功：回填 `trade_no`、`pay_url`，返回 `_payload`；失败：本地置 2 + 尽力 `close_payment` 清理平台废单，返回 502 网关原话。

**通知**（`pay_notify`）：验签（平台公钥）→ 校验 `pid` → 取单 → 已支付幂等直接 `success` → `trade_status != TRADE_SUCCESS` 也回 `success`（避免平台重试风暴）→ 金额换算成分**必须等于订单金额** → `_activate` 置 1、写 `paid_at`/`end_at`/`trade_no`/`notify_raw` → 回 `success`。

**查单兜底**（`_sync_from_platform`）：仅 `status=0`、下单 ≥3s、同单距上次查单 ≥ `EZFP_QUERY_MIN_GAP_SECONDS`(15s) 才查；返回 `status==1` 则 `_activate`。`_last_query_at` 超 512 条清空防内存膨胀。

**`_activate`**：`current_end = max_end_at(user)`；`end_at = next_end_at(current_end, plan_months)`；写 `paid_at`、`end_at`、`trade_no`、`notify_raw`。

---

## 8. 客户端要点（`Pay.jsx`）

- 平台返回内容四路分派（`kindOf` + 后端 `pay_kind` 优先）：
  - `jump` → `@capacitor/browser`（Custom Tabs）打开 H5 收银台；非原生环境 `window.open`
  - `scheme` → `window.location.href = weixin://… / alipays://…` 直接唤起渠道 App
  - `qrcode` → 页内二维码弹层（`qrcode-generator` 内联 SVG）
  - `html` → 视为异常，提示重新下单
- 轮询：`setInterval` 2.5s，总时长 180s 超时可刷新；订单 `status=2` → 提示「订单已关闭，请重新下单」回 idle；`status=1` → `settle` 成功态并回调 `onPaid` 刷新会员。
- 回前台补查：`appUrlOpen`（`dormsign://` 深链）、`visibilitychange`、`focus`、`appStateChange` 四个监听都会立刻 `check()`。
- 用户可反复点「重新打开支付页」；后端复用逻辑保证不会重复建单。

---

## 9. 安全与风控

### 9.1 安全设计
- 密钥只存服务端 `.env`，客户端/前端**永远拿不到**商户密钥与平台公钥。
- 请求签名：非空参数剔除 `sign/sign_type`，按 key ASCII 升序 `k=v&k=v`，PKCS1v15 + SHA-256，base64。验签同理（`ezfp.py:76-112`）。
- 通知三重校验：验签 → `pid` 一致 → 金额 cents 严格相等；失败一律 400 并落日志。
- 订单归属校验：`/status` 与 `/orders` 只返回本人订单。
- 客户端 IP：内网/回环/保留地址不传（`_public_ip`），否则网关回「系统异常无法完成付款」。
- 错误提示干净：网关英文异常不直接暴露给用户（`cleanServerMsg`）。

### 9.2 易支付 IP 风控（**最重要历史教训**）
- **2026-12-03 22:12** 起建单接口持续返回「系统异常无法完成付款」，同参数 22:12 前可成功；平台订单号调关单返回 `[ACQ.TRADE_NOT_EXIST]交易不存在` → 失败点在平台→上游收单，不是我方签名/参数。
- 推断诱因：早期联调高频建单 + 客户端每 2.5s 转发查单（单笔可达 40+ 次/分钟级），触发平台风控/通道频率限制。
- 已在 `2.0.17` 落三项降风控改造（复用 600s / 建单退避 15s / 查单节流 15s），之后线上：
  - `下单失败` 日志 **0** 条、`查单失败` **0** 条（12-03 至今）
  - 关闭单 54 条**全部有 pay_url**（用户弃单/被复用关闭），无 pay_url 的建单失败单 **0** 条
  - 复用命中 20 次
- **运营纪律**：不要对 `/api/pay/create` 真实下单做压测；不要在服务端 curl 平台接口；同一订单 `/status` 轮询已有节流，别绕过它写脚本刷。离线验证用 `verify_pay.py`（完全 mock）。
- 若再发生「系统异常无法完成付款」：先在商户后台看「未支付订单堆积/通道状态/是否被风控」，再考虑联系易支付客服解封；**不要靠重试**。

---

## 10. 线上现状（2026-12-15 11:20 快照）

数据库：`/www/wwwroot/dorm-sign-auto/data/dorm_sign.db`（5,148,672 B，07:22 最后写入）。

### 10.1 订单总览

| 状态 | 单数 | 金额 |
|---|---|---|
| 1 已支付 | **360** | **￥960.00** |
| 2 已关闭 | 54 | ￥268.00（未付） |
| 3 已退款 | 1 | ￥2.00 |
| 0 待支付 | 1 | ￥2.00 |
| 合计 | 416 | — |

已支付拆分：`month` ￥2 ×337 = ￥674；`year` ￥22 ×13 = ￥286；其余 10 张 0 元单（`pay_type=admin`，含 8 张 `plan_months=11988`、1 张 `1188`、1 张 month）。去重付费用户 **355 人**。支付渠道：`wxpay` 317 单 / `alipay` 33 单 / `admin` 10 单。

### 10.2 按日趋势（已支付单数 / 金额）

| 日期 | 单数 | 金额 |
|---|---|---|
| 12-08 | 58 | ￥114 |
| 12-09 | 28 | ￥54 |
| 12-10 | 23 | ￥66 |
| 12-11 | 9 | ￥18 |
| 12-12 | 7 | ￥14 |
| 12-13 | 6 | ￥12 |
| 12-14 | 10 | ￥18 |
| 12-15（至 07:22） | 0 | ￥0 |

（12-07 为付费墙 15:30 生效当天，208 单/￥656，是全周期峰值；12-08 58 单/￥114 中 57 张月卡 + 1 张 0 元赠送单。前期日明细见 MySQL 本地镜像 `dorm_sign_prod.pay_orders` 或线上库；注意快照时间不同数字会有差异。）

### 10.3 日志健康度（12-03 至今 journalctl）
- `订单已支付` 351 条（与首批上线后 360 单量级一致，早期 9 单在日志轮转前）
- `验签失败` 3 条，全是 Dec 03 22:35（2 次）与 Dec 05 06:41（1 次）的空参数请求（日志里参数为空 `{}`），属扫描/探测请求，已返回 400，**无资金影响**
- `下单失败` 0、`查单失败` 0、`建单过快` 0、`复用未支付` 20

---

## 11. 运维 SOP

### 11.1 部署（代码改动后）
```bash
# 本地仓库（Windows）：C:\Users\Administrator\WorkBuddy\2026-11-01-20-10-47
DEPLOY_PASS=<root密码> python qa/deploy_release_2016.py --apply   # 会合并远端 .env 的 EZFP_* 再重启
```
- 后端文件清单在 `qa/deploy_release_2016.py::BACKEND_FILES`；纯支付改动一般涉及 `app/api/v1/pay.py`、`app/services/ezfp.py`、`plans.py`、`subscription.py`、`paywall.py`、`crud/pay_order.py`、`models/pay_order.py`、`schemas/pay.py`、`core/config.py`。
- 不要手改服务器 `.env` 里的 `EZFP_*` 后再用脚本覆盖——脚本会先读远端 `.env` 再合并本地同名键，**以本地 `.env` 为准**；改配置请直接改本地 `.env` 或服务器后单独 `systemctl restart dorm-sign-auto`。
- 线上服务：`systemctl status|restart dorm-sign-auto`；`journalctl -u dorm-sign-auto -f`。

### 11.2 改价 / 换套餐
1. 改本地与服务器 `.env` 的 `EZFP_PLANS`（JSON），保持一致。
2. `systemctl restart dorm-sign-auto`。
3. 验证：`curl -s http://127.0.0.1:8805/api/pay/plans` 看价格；`/api/pay/membership` 看不到价格，前端价格卡来自 `/plans` + `FALLBACK`（前端只做兜底，正常读接口）。
4. 已下单未支付的旧价订单不受影响（复用条件含金额一致，改价后旧单不会被复用，会新建单）。

### 11.3 开关付费墙 / 改生效时间
```bash
# 服务器
sed -i 's/^PAYWALL_ENABLED=.*/PAYWALL_ENABLED=false/' /www/wwwroot/dorm-sign-auto/.env
systemctl restart dorm-sign-auto
curl -s http://127.0.0.1:8805/api/pay/paywall   # 期望 enforced:false
```
发版前想「先上线再收费」：把 `PAYWALL_START_AT` 设成未来时间（格式 `2026-12-07T15:30:00`），到点自动校验，不需要重启之外的任何操作。

### 11.4 用户说「付了钱没开通」排查顺序
1. `SELECT * FROM pay_orders WHERE user_id=? ORDER BY id DESC LIMIT 5;`（服务器 `sqlite3` 只读）：看最新单 `status`、`paid_at`、`pay_url`。
2. `journalctl -u dorm-sign-auto --since '-30 min' | grep -E '订单已支付|查单失败|下单失败|验签失败|异步通知'`：看有没有该单的通知/查单记录。
3. 若 `status=0` 且 `created_at` 已 >3s：让用户停留在支付页 / 重进支付页，触发 `/status` 节流查单（或等用户下次打开 App）。**不要手动频繁 curl `/status`**（虽已节流，但避免叠加）。
4. 若 `status=0` 且查单返回仍为未支付：用户实际未完成付款（平台未回调）；凭 `out_trade_no` 去商户后台核对。
5. 若查单 `status=1` 但循环不结束：属于前端问题（看 `Pay.jsx` `settle/check`），后端 402/200 可用 curl 复核。
6. 若金额与订单不符（极少）：看 `notify_raw` 原文与日志 `异步通知金额不符`。

### 11.5 退款 / 补单 / 手工赠送
- **退款**：当前没有自动退款接口（`ezfp.py` 未封装 `/api/pay/refund`）。
  1. 商户后台按 `out_trade_no` 发起退款（人工）。
  2. 本地 `UPDATE pay_orders SET status=3, updated_at=datetime('now','localtime') WHERE out_trade_no=…;`（这样该单不再计入会员有效期）。
  3. 若用户仍有其他已支付单，会员按剩余最晚 `end_at` 计算；需向用户说明到期日变化。
- **补单**（平台已付但通知/查单都没落地，极少）：先在商户后台确认已收款 → 本地把该单 `status=1, paid_at=…` 并按 `next_end_at` 写 `end_at`（**注意**：直接改库不会触发续费顺延计算，务必手算或写脚本调用 `subscription.next_end_at`）。
- **手工赠送**（历史做法）：直接插一条 `pay_orders`：`out_trade_no='GRANT'+时间戳`、`plan_code='year'`、`plan_months=11988`（999 年）、`amount_cents=0`、`pay_type='admin'`、`status=1`、`paid_at/end_at` 按规则填。现有 10 张 admin 单即由此产生。

### 11.6 密钥轮换（交接后建议立即做）
1. 商户后台重新生成「商户 RSA 密钥对」，复制新的私钥（PKCS#8 base64）与平台公钥（平台公钥通常不变，按后台显示为准）。
2. 写回 `.env` 的 `EZFP_PRIVATE_KEY`（和 `EZFP_PLATFORM_PUBLIC_KEY`）→ `systemctl restart dorm-sign-auto`。
3. 自检：`python dorm-sign-auto/verify_pay.py` 本地应仍 65/65；然后**只做一次**真实小额下单验证签名被平台接受（注意风控纪律：一次即止，别重试）。如平台返回签名错误，先核对是否把私钥/公钥粘贴颠倒、或换行被吃掉（`_to_pem` 会自动补 PEM 头）。
4. 旧私钥确认失效后销毁。

### 11.7 回滚
- 代码回滚：git revert + 重新部署；数据库只新增 `pay_orders` 表/字段（`_ensure_columns` 幂等），回滚版本对多出的表无影响。
- 紧急止血（不看代码）：`.env` 设 `EZFP_ENABLED=false` → 下单返回 503；`PAYWALL_ENABLED=false` → 恢复全免费签到。两者均只需重启服务，**不会影响已支付用户的到期时间**（`max_end_at` 仍按历史单计算）。

### 11.8 常用只读查询
```sql
-- 今日已付
SELECT COUNT(*), SUM(amount_cents)/100.0 FROM pay_orders
 WHERE status=1 AND date(paid_at)=date('now','localtime');
-- 该用户会员到期
SELECT MAX(end_at) FROM pay_orders WHERE user_id=? AND status=1;
-- 最近 10 单
SELECT out_trade_no,status,amount_cents,pay_type,created_at,paid_at,end_at
  FROM pay_orders ORDER BY id DESC LIMIT 10;
```
线上库是 WAL 模式，远程查询用 `sqlite3 'file:...?mode=ro'`（只读 URI），或先 `qa/pull_prod_db.py` 拉快照（会走服务端 backup API，一致性快照）。`qa/sqlite_to_mysql.py` 可把快照转 MySQL 供本地分析。

---

## 12. 测试

| 脚本 | 覆盖 | 运行 |
|---|---|---|
| `dorm-sign-auto/verify_pay.py`（**65 项**） | 会员期计算、RSA 签名/验签、下单→通知→状态全链路、金额/pid 校验、复用/关闭/退避/查单节流、clientip 过滤 | 离线、mock 平台；本机用 `C:\Users\Administrator\AppData\Local\Programs\Python\Python312\python.exe verify_pay.py`（3.13 的 pydantic_core 不兼容） |
| `qa/test_paywall.py`（33 项） | 付费墙时间窗、拦截/放行、自动调度日志 | 离线 |
| `qa/probe_paywall_ui.cjs`（9 项） | 402 toast + 去开通跳转 | CDP mock |
| `qa/pay_shot.cjs` / `probe_pay_svc.cjs` | 支付页 390×844@2x 截图与几何比对 | CDP 全拦截 mock，**不碰线上网关** |

原则：**任何测试不得触发真实网关下单/查单/关单**（`verify_pay.py` 已全 mock）。

---

## 13. 已知问题 / 待办 / 风险

1. **易支付风控**：见 §9.2。属于通道侧，代码只能降低触发概率，不能根治；建议保留「一次只测一单」的纪律。
2. **自动退款未做**：仅在商户后台人工退 + 改库（§11.5）。若要补，需在 `ezfp.py` 加 `/api/pay/refund` 封装并在管理端加操作入口（当前无管理前端）。
3. **套餐仅两档**：月/年，无季度；新增需改设计稿与五处代码（§1.1）。
4. **`pay_url` 复用窗口 600s**：用户若 10 分钟内换回同套餐同渠道会拿到同一挂单地址；若平台侧该单已过期，用户点开可能失败 → 前端「重新打开支付页」仍有效，超 10 分钟自动新建。
5. **退款单与会员**：`status=3` 会立即从 `max_end_at` 剔除，若用户只有这一单，会员立刻失效；操作前先确认用户是否还有其他有效订单。
6. **订单表无 `updated_at` 索引**：按时间排障用 `id` 或 `created_at`；`updated_at` 字段由 ORM 维护，手写 SQL 改状态时建议连带更新。
7. **通知重试风暴**：已对「非成功状态」回 `success` 抑制；如平台侧未来改协议需复核 `pay.py:329-334`。
8. **`verify_pay.py` 需 Python 3.12**：本机 3.13 环境跑不了（pydantic_core 兼容），接手人注意用 3.12 解释器。
9. **`EZFP_ORDER_*`、`EZFP_QUERY_MIN_GAP_SECONDS` 线上用默认值**：如需调，写进 `.env` 后重启。
10. **公开仓含支付实现（不含密钥）**：`dingyuanyuan1100-bot/dorm-sign-auto` 已公开含 `pay.py/ezfp.py/paywall.py`；接手后注意不要误把 `.env` 或任何密钥提交进去（`.gitignore` 已含 `.env`）。

---

## 14. 交接清单（受让方逐项确认）

| # | 事项 | 状态 |
|---|---|---|
| 1 | 代码仓库两个 remote 可推送（`origin=Cogmint/dorm-sign`、`upstream=dingyuanyuan1100-bot/dorm-sign-auto`）；`git credential fill` 可取 GitHub token | ☐ |
| 2 | 服务器 `root@175.24.230.58` 密码已交接，能 SSH / `systemctl` / `journalctl` | ☐ |
| 3 | 易支付商户后台账号（`www.ezfp.cn`，pid=9103）已交接，可看订单/通道/退款/重置密钥 | ☐ |
| 4 | `.env` 中 `EZFP_PRIVATE_KEY`、`EZFP_PLATFORM_PUBLIC_KEY` 已确认可读取；**并已按 §11.6 完成密钥轮换** | ☐ |
| 5 | 能解释 §10 的订单数字（416/360/￥960）与 §9.2 的风控纪律 | ☐ |
| 6 | 跑通 `verify_pay.py` 65/65、能本地起后端做只读 `/api/pay/plans` 验证 | ☐ |
| 7 | 知道 `PAYWALL_ENABLED=false` / `EZFP_ENABLED=false` 两个紧急开关的位置与效果 | ☐ |
| 8 | 知道退款/补单/手工赠送的手工流程（§11.5） | ☐ |

---

*本文档位置：`docs/handover/PAYMENT.md`。如与代码冲突，以代码为准；改动支付相关逻辑请同步更新本文件第 3/4/6/7/11 节。*
