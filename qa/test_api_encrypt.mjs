// 验证 api.js 的加密集成：敏感请求自动封包、DECRYPT_FAILED 时明文重试一次。
import { canEncrypt } from "../dorm-app/src/crypto.js";

// ---- 最小 DOM/存储桩 ----
const store = new Map();
globalThis.localStorage = {
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: (k) => store.delete(k),
};

let calls = [];
let responder = null;

globalThis.fetch = async (url, init) => {
  calls.push({ url: String(url), init });
  return responder(String(url), init);
};

const { authApi } = await import("../dorm-app/src/api.js");

let pass = 0;
let fail = 0;
function check(name, cond, detail = "") {
  if (cond) {
    pass += 1;
    console.log(`PASS ${name}`);
  } else {
    fail += 1;
    console.log(`FAIL ${name} ${detail}`);
  }
}

const json = (obj, status = 200) =>
  new Response(JSON.stringify(obj), {
    status,
    headers: { "content-type": "application/json" },
  });

const parseBody = (c) => {
  try {
    return JSON.parse(c.init.body);
  } catch {
    return null;
  }
};

async function main() {
  check("WebCrypto 可用", canEncrypt());

  // ---- 1. 正常加密登录 ----
  calls = [];
  responder = () => json({ success: true, data: { token: "qa-token" } });
  await authApi.login("qa_alice", "Pa55w0rd!");

  check("只发一次请求", calls.length === 1, `calls=${calls.length}`);
  const body1 = parseBody(calls[0]);
  check("请求体是信封", !!body1 && body1._enc === 1 && !!body1.ct, JSON.stringify(body1)?.slice(0, 80));
  check("明文密码未出现在请求体", !calls[0].init.body.includes("Pa55w0rd!"));
  check("带加密标记头", calls[0].init.headers["X-Transfer-Enc"] === "1");

  // ---- 2. 服务端拒绝解密 → 明文重试一次 ----
  calls = [];
  let first = true;
  responder = () => {
    if (first) {
      first = false;
      return json({ success: false, code: "DECRYPT_FAILED", msg: "加密请求无法解析" }, 400);
    }
    return json({ success: true, data: { token: "qa-token" } });
  };
  const r = await authApi.login("qa_bob", "Pa55w0rd!");
  check("降级后登录仍成功", r?.token === "qa-token", JSON.stringify(r));
  check("发生两次请求", calls.length === 2, `calls=${calls.length}`);
  const body2 = parseBody(calls[1]);
  check("第二次为明文", !!body2 && !body2._enc && body2.username === "qa_bob", JSON.stringify(body2));

  // ---- 3. 降级后不再尝试加密（同进程内） ----
  calls = [];
  responder = () => json({ success: true, data: { token: "qa-token" } });
  await authApi.login("qa_carol", "x1234567");
  const body3 = parseBody(calls[0]);
  check("后续请求直接明文", !!body3 && !body3._enc, JSON.stringify(body3)?.slice(0, 60));

  console.log();
  console.log(fail === 0 ? `ALL_PASS ${pass}/${pass + fail}` : `HAS_FAILURE ${fail}`);
  process.exit(fail === 0 ? 0 : 1);
}

main().catch((e) => {
  console.error("FATAL", e);
  process.exit(1);
});
