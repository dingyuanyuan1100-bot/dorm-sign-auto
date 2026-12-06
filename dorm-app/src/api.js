

import { canEncrypt, sealBody } from "./crypto.js";

const TOKEN_KEY = "dorm.token";

/**
 * 服务端明确拒绝解密时置位，本进程内不再尝试加密，直接发明文。
 * 目的是避免"服务端密钥没配好 → 所有人都登不上"的锁死事故。
 * 只在服务端返回 DECRYPT_FAILED 时触发，不会因普通网络错误降级。
 */
let encryptBroken = false;

/** 读 JWT 的 exp（毫秒）；解析不出来返回 0，交给服务端判定 */
function tokenExpMs(token) {
  try {
    const part = String(token || "").split(".")[1];
    if (!part) return 0;
    const json = JSON.parse(atob(part.replace(/-/g, "+").replace(/_/g, "/")));
    return Number(json.exp || 0) * 1000;
  } catch {
    return 0;
  }
}


export const API_ORIGIN = "https://www.wuxianshitu.icu";


const SAME_ORIGIN =
  typeof location !== "undefined" && location.origin === API_ORIGIN;


const env = (import.meta.env || {});
export const API_BASE =
  env.VITE_API_BASE !== undefined && env.VITE_API_BASE !== ""
    ? env.VITE_API_BASE
    : env.DEV || SAME_ORIGIN
      ? ""
      : API_ORIGIN;

export class ApiError extends Error {
  constructor(msg, status) {
    super(msg);
    this.name = "ApiError";
    this.status = status;

    this.unknownOutcome = false;
  }
}

export const tokenStore = {
  get: () => {
    try {
      const t = localStorage.getItem(TOKEN_KEY) || "";
      if (!t) return "";
      // 本地已过期的令牌直接丢掉，避免带着它做无意义的请求
      const exp = tokenExpMs(t);
      if (exp && Date.now() >= exp) {
        localStorage.removeItem(TOKEN_KEY);
        return "";
      }
      return t;
    } catch {
      return "";
    }
  },
  set: (t) => {
    try {
      localStorage.setItem(TOKEN_KEY, t);
    } catch {
      
    }
  },
  clear: () => {
    try {
      localStorage.removeItem(TOKEN_KEY);
    } catch {
      
    }
  },
};

let onUnauthorized = null;
export const setUnauthorizedHandler = (fn) => {
  onUnauthorized = fn;
};

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));


function emitNet(ok, msg) {
  if (typeof window === "undefined") return;
  try {
    window.dispatchEvent(new CustomEvent("dorm:net", { detail: { ok, msg } }));
  } catch {
    
  }
}


function targetLabel(url) {
  if (/^https?:/.test(url)) return url.replace(/\/api\/.*$/, "");
  if (typeof location !== "undefined") return `${location.origin}（经开发服务器代理）`;
  return url;
}

const IDEMPOTENT = new Set(["GET", "HEAD", "OPTIONS"]);


function connFailMessage(url, timeoutHit) {
  try {
    console.warn(`[dorm] 请求失败：${timeoutHit ? "超时" : "网络不可达"} · ${targetLabel(url)}`);
  } catch {
    
  }
  return "网络问题，请稍后重试";
}


function cleanServerMsg(payload) {
  const raw = String(payload?.msg || "").trim();
  if (!raw || raw.length > 30) return "";
  if (/[A-Za-z]{8,}|\/|\\|HTTP|\b[45]\d{2}\b|\{|\}/.test(raw)) return "";
  return raw;
}


let lastOkAt = 0;
export const linkIdle = () => (lastOkAt ? Date.now() - lastOkAt : Infinity);


export async function warmLink() {
  if (!tokenStore.get()) return false;
  if (Date.now() - lastOkAt < 4000) return true;
  try {
    await request("/api/auth/me", { silent: true, retries: 2 });
    return true;
  } catch {
    return false;
  }
}

async function request(
  path,
  {
    method = "GET",
    body,
    auth = true,
    timeout = 30000,
    retries,
    silent = false,
    encrypt = false,
    _encRetry = false,
  } = {},
) {
  const headers = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const token = tokenStore.get();
  if (auth && token) headers.Authorization = `Bearer ${token}`;

  // 敏感写请求走信封加密；加密不可用时退回明文，保证功能不中断
  let sendBody = body;
  let usedEnc = false;
  if (encrypt && body !== undefined && !encryptBroken && !_encRetry && canEncrypt()) {
    try {
      sendBody = await sealBody(body);
      usedEnc = true;
      headers["X-Transfer-Enc"] = "1";
    } catch (e) {
      console.warn("[dorm] 信封加密失败，本次按明文发送", e);
      sendBody = body;
    }
  }

  const url = `${API_BASE}${path}`;
  const isWrite = !IDEMPOTENT.has(method.toUpperCase());

  const maxAttempts = retries ?? (isWrite ? 1 : 3);

  let res;
  for (let attempt = 1; ; attempt++) {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), timeout);
    try {
      res = await fetch(url, {
        method,
        headers,
        body: sendBody === undefined ? undefined : JSON.stringify(sendBody),
        signal: ctrl.signal,
        cache: "no-store",
      });
      clearTimeout(timer);
      break;
    } catch (e) {
      clearTimeout(timer);
      const timeoutHit = e.name === "AbortError";

      if (!timeoutHit && attempt < maxAttempts) {
        await sleep(300 * attempt);
        continue;
      }
      const err = timeoutHit
        ? new ApiError(connFailMessage(url, true), 0)
        : new ApiError(connFailMessage(url, false), 0);

      err.unknownOutcome = isWrite;

      if (!isWrite && !silent) emitNet(false, err.message);
      throw err;
    }
  }
  lastOkAt = Date.now();
  emitNet(true);

  let payload = null;
  const text = await res.text();
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      throw new ApiError(
        res.status >= 500 ? "服务暂时不可用，请稍后重试" : "操作失败，请稍后重试",
        res.status,
      );
    }
  }

  // 服务端拒绝解密（私钥未配置或已轮换）：降级为明文重试一次，避免功能锁死
  if (res.status === 400 && payload?.code === "DECRYPT_FAILED" && usedEnc) {
    console.warn("[dorm] 服务端拒绝解密，后续请求改用明文传输");
    encryptBroken = true;
    return request(path, {
      method,
      body,
      auth,
      timeout,
      retries,
      silent,
      encrypt: false,
      _encRetry: true,
    });
  }

  if (res.status === 401) {
    tokenStore.clear();
    onUnauthorized?.();

    const credential = /\/(login|register)$/.test(path);
    throw new ApiError(credential ? "账号或密码错误" : "登录已过期，请重新登录", 401);
  }

  if (!res.ok || payload?.success === false) {
    const fallback =
      res.status === 429
        ? "尝试次数过多，请稍后再试"
        : res.status >= 500
          ? "服务暂时不可用，请稍后重试"
          : "操作失败，请稍后重试";
    const err = new ApiError(res.status === 429 ? fallback : cleanServerMsg(payload) || fallback, res.status);

    if (isWrite && res.status >= 500) err.unknownOutcome = true;
    throw err;
  }

  return payload?.data;
}


export const authApi = {
  login: (username, password) =>
    request("/api/auth/login", {
      method: "POST",
      body: { username, password },
      auth: false,
      encrypt: true,
    }),
  register: (username, password) =>
    request("/api/auth/register", {
      method: "POST",
      body: { username, password },
      auth: false,
      encrypt: true,
    }),
  me: () => request("/api/auth/me"),
  // 返回是否成功通知服务端吊销；网络失败也由调用方清本地，但会给出不同提示
  logout: () =>
    request("/api/auth/logout", { method: "POST" })
      .then(() => true)
      .catch(() => false),
};


// 忘记密码：学号 + 晚寝密码验证身份 → 选账号 → 重置
export const recoverApi = {
  verify: (student_id, password) =>
    request("/api/auth/recover/verify", {
      method: "POST",
      body: { student_id, password },
      auth: false,
      timeout: 45000,
      encrypt: true,
    }),
  reset: (ticket, user_id, password) =>
    request("/api/auth/recover/reset", {
      method: "POST",
      body: { ticket, user_id, password },
      auth: false,
      encrypt: true,
    }),
};


export const dormApi = {
  get: () => request("/api/dorm-account"),
  bind: (student_id, password, nickname = "") =>
    request("/api/dorm-account", {
      method: "PUT",
      body: { student_id, password, nickname },
      timeout: 45000,
      encrypt: true,
    }),
  unbind: () => request("/api/dorm-account", { method: "DELETE" }),
};


export const locationApi = {
  list: () => request("/api/locations"),
  create: (payload) => request("/api/locations", { method: "POST", body: payload, timeout: 15000 }),
  update: (id, payload) => request(`/api/locations/${id}`, { method: "PUT", body: payload, timeout: 15000 }),
  remove: (id) => request(`/api/locations/${id}`, { method: "DELETE", timeout: 15000 }),
  setDefault: (id) => request(`/api/locations/${id}/default`, { method: "POST", timeout: 15000 }),
  fromTask: () => request("/api/locations/from-task", { timeout: 45000 }),
};


export const scheduleApi = {
  list: () => request("/api/schedules"),
  create: (payload) => request("/api/schedules", { method: "POST", body: payload, timeout: 15000 }),
  update: (id, payload) => request(`/api/schedules/${id}`, { method: "PUT", body: payload, timeout: 15000 }),
  remove: (id) => request(`/api/schedules/${id}`, { method: "DELETE", timeout: 15000 }),
  run: (id) => request(`/api/schedules/${id}/run`, { method: "POST", timeout: 60000 }),
};


export const logApi = {
  list: (limit = 50) => request(`/api/logs?limit=${limit}`),
  stats: () => request("/api/logs/stats"),
};

// 订阅支付：下单只拿跳转地址，密钥全在服务端
export const payApi = {
  plans: () => request("/api/pay/plans", { auth: false }),
  membership: () => request("/api/pay/membership"),
  create: (plan, type) =>
    request("/api/pay/create", { method: "POST", body: { plan, type: type || null }, timeout: 45000 }),
  status: (outTradeNo) => request(`/api/pay/status/${encodeURIComponent(outTradeNo)}`),
  orders: () => request("/api/pay/orders"),
};

export const feedbackApi = {
  submit: ({ type, content, images }) =>
    request("/api/feedback", {
      method: "POST",
      body: { type, content, images },
      timeout: 45000,
      encrypt: true,
    }),
  list: () => request("/api/feedback"),
  detail: (id) => request(`/api/feedback/${id}`),
};
