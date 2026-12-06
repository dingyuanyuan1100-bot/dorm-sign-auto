/**
 * 传输层信封加密（混合加密）。
 *
 * 每个写请求生成一次性 AES-256-GCM 密钥加密业务 JSON，
 * 再用服务端 RSA 公钥（OAEP-SHA256）包裹该密钥：
 *   { _enc: 1, k: RSA(aesKey), iv, ct: ciphertext||tag }
 * 服务端用私钥解开，前端拿不到私钥，抓包也看不到明文。
 *
 * 边界：公钥内置在包内，能改 JS 的攻击者也能换公钥，
 * 因此这层防的是被动抓包与明文日志，不替代 HTTPS / 证书绑定。
 */

// 与服务端 dorm-sign-auto/keys/transfer_private.pem 配对；
// 指纹 SHA-256 = 747272c1f71c6c2834ba52a580e829b62b0d90cf4578952af5cbcf848114fe56
const TRANSFER_PUB_B64 =
  "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAoWM5FWpqhio30HHuvDtFk+Ku0qSGPd1NXDaf+ilivMJv1ncxKXynLBy88gt3wyFi+15FHdlg8XQkhvpbAGW1tlPV5DVkO1OEYajrHmbQFYCO1OI4xPiSdNsjWShlT6hhNTH1lpKNszhGg/fCAppUVQjS9dzYELJkJJXCTOtl0D9nrHOBwvqd8psvpPUqCFokrW4EH5eiuJSUL5mjeMJ5vq99P12GRgQtkOKFzrFkvHDqi3g2Gp2w8h2pnF6G475j3fFpO6wUQJlZtGmwAve6fI7OHSNfda/XaRZrS6TSSSfGJUJUV80P5ri9j/oj5N+LQbvJQzt3hXr4UT3s9iQ+DQIDAQAB";

let _pubPromise = null;

function b64ToBytes(b64) {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function bytesToB64(bytes) {
  const view = new Uint8Array(bytes);
  let bin = "";
  // 分块拼接，避免大数组一次性展开导致调用栈溢出
  const CHUNK = 0x8000;
  for (let i = 0; i < view.length; i += CHUNK) {
    bin += String.fromCharCode.apply(null, view.subarray(i, i + CHUNK));
  }
  return btoa(bin);
}

/** WebCrypto 是否可用（Android WebView 在 https/localhost 下均为安全上下文） */
export function canEncrypt() {
  return (
    typeof crypto !== "undefined" &&
    !!crypto.subtle &&
    typeof crypto.subtle.encrypt === "function" &&
    typeof crypto.subtle.importKey === "function"
  );
}

function importPubKey() {
  if (!_pubPromise) {
    _pubPromise = crypto.subtle.importKey(
      "spki",
      b64ToBytes(TRANSFER_PUB_B64),
      { name: "RSA-OAEP", hash: "SHA-256" },
      false,
      ["encrypt"],
    );
  }
  return _pubPromise;
}

/**
 * 把业务对象封装成信封。抛错表示加密不可用，调用方应退回明文。
 */
export async function sealBody(obj) {
  const pub = await importPubKey();

  const aes = await crypto.subtle.generateKey(
    { name: "AES-GCM", length: 256 },
    true,
    ["encrypt"],
  );
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const plain = new TextEncoder().encode(JSON.stringify(obj));
  const ct = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, aes, plain);

  const rawKey = await crypto.subtle.exportKey("raw", aes);
  const wrapped = await crypto.subtle.encrypt({ name: "RSA-OAEP" }, pub, rawKey);

  return {
    _enc: 1,
    k: bytesToB64(wrapped),
    iv: bytesToB64(iv),
    ct: bytesToB64(ct),
  };
}
