// 用 WebCrypto 生成一个信封，模拟真实客户端行为。
// 用法：node qa/make_envelope.mjs <公钥base64> '<JSON>'
import { webcrypto } from "node:crypto";

const { subtle } = webcrypto;
const pubB64 = process.argv[2];
const payload = JSON.parse(process.argv[3]);

const der = Buffer.from(pubB64, "base64");
const pub = await subtle.importKey(
  "spki",
  der,
  { name: "RSA-OAEP", hash: "SHA-256" },
  false,
  ["encrypt"],
);

const aes = await subtle.generateKey({ name: "AES-GCM", length: 256 }, true, ["encrypt"]);
const iv = webcrypto.getRandomValues(new Uint8Array(12));
const pt = new TextEncoder().encode(JSON.stringify(payload));
const ct = await subtle.encrypt({ name: "AES-GCM", iv }, aes, pt);
const raw = await subtle.exportKey("raw", aes);
const wrapped = await subtle.encrypt({ name: "RSA-OAEP" }, pub, raw);

const b64 = (buf) => Buffer.from(new Uint8Array(buf)).toString("base64");
process.stdout.write(
  JSON.stringify({ _enc: 1, k: b64(wrapped), iv: b64(iv), ct: b64(ct) }),
);
