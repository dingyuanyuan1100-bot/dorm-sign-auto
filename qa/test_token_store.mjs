// 本地验证 tokenStore 的过期清理：不发网络请求、不碰线上。
// 运行：node qa/test_token_store.mjs
const store = new Map();
globalThis.localStorage = {
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: (k) => store.delete(k),
  clear: () => store.clear(),
};

const { tokenStore } = await import("../dorm-app/src/api.js");

const jwt = (payload) => {
  const b64 = (s) => Buffer.from(JSON.stringify(s)).toString("base64url");
  return `${b64({ alg: "HS256", typ: "JWT" })}.${b64(payload)}.sig`;
};

let failed = 0;
const check = (name, cond, detail = "") => {
  console.log(`${cond ? "PASS" : "FAIL"} ${name} ${detail}`);
  if (!cond) failed += 1;
};

// 1. 已过期 token：读时清除
const expired = jwt({ sub: "1", exp: Math.floor(Date.now() / 1000) - 60 });
tokenStore.set(expired);
check("过期 token 读到空", tokenStore.get() === "");
check("过期 token 已从 localStorage 清除", !store.has("dorm.token"));

// 2. 有效 token：原样返回
const valid = jwt({ sub: "1", exp: Math.floor(Date.now() / 1000) + 3600 });
tokenStore.set(valid);
check("有效 token 原样返回", tokenStore.get() === valid);

// 3. 没有 exp（旧令牌）：不擅自丢弃，交给服务端判定
const noExp = jwt({ sub: "1" });
tokenStore.set(noExp);
check("无 exp token 保留", tokenStore.get() === noExp);

// 4. 非 JWT 字符串：不误删
tokenStore.set("opaque-session-token");
check("非 JWT token 保留", tokenStore.get() === "opaque-session-token");

// 5. clear 后为空
tokenStore.clear();
check("clear 后为空", tokenStore.get() === "");

if (failed) process.exit(1);
console.log("ALL_PASS");
