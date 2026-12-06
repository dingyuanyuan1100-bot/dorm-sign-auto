// 验证真实前端 crypto.js：WebCrypto 封包 → Python 私钥解包。
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { canEncrypt, sealBody } from "../dorm-app/src/crypto.js";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const PROJ = path.resolve(HERE, "..");
const PY =
  "C:/Users/Administrator/AppData/Local/Programs/Python/Python312/python";
const TMP = fs.mkdtempSync(path.join(os.tmpdir(), "dorm-front-crypto-"));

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

function roundTrip(payload, tag) {
  const envPath = path.join(TMP, `${tag}.env.json`);
  const expPath = path.join(TMP, `${tag}.exp.json`);
  fs.writeFileSync(expPath, JSON.stringify(payload), "utf8");
  return sealBody(payload).then((env) => {
    fs.writeFileSync(envPath, JSON.stringify(env), "utf8");
    const out = execFileSync(
      PY,
      [path.join(HERE, "unseal_file.py"), envPath, expPath],
      { cwd: PROJ, encoding: "utf8" },
    ).trim();
    return { env, out };
  });
}

async function main() {
  check("WebCrypto 可用", canEncrypt() === true);

  const cases = [
    ["login", { username: "qa_alice", password: "Pa55w0rd!" }],
    ["cn", { username: "张三", password: "中文密码123", note: "含 emoji 😀" }],
    ["bind", { student_id: "2023123456", password: "dorm@2024", nickname: "小明" }],
  ];

  for (const [tag, payload] of cases) {
    const { env, out } = await roundTrip(payload, tag);
    check(`信封结构 ${tag}`, env._enc === 1 && !!env.k && !!env.iv && !!env.ct);
    check(`密文不含明文 ${tag}`, !JSON.stringify(env).includes(payload.password));
    check(`Python 解包一致 ${tag}`, out === "OK", out);
  }

  // 两次加密同一内容必须产生不同密文（IV 随机）
  const a = await sealBody({ x: 1 });
  const b = await sealBody({ x: 1 });
  check("IV 随机（密文不同）", a.iv !== b.iv && a.ct !== b.ct);
  check("包裹密钥不同", a.k !== b.k);

  console.log();
  console.log(fail === 0 ? `ALL_PASS ${pass}/${pass + fail}` : `HAS_FAILURE ${fail}`);
  fs.rmSync(TMP, { recursive: true, force: true });
  process.exit(fail === 0 ? 0 : 1);
}

main().catch((e) => {
  console.error("FATAL", e);
  process.exit(1);
});
