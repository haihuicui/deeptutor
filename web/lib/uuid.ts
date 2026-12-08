/**
 * A v4 UUID that works outside secure contexts.
 *
 * `crypto.randomUUID` is defined only in a secure context, so on a plain-HTTP
 * deployment — a LAN box, a VPS without TLS — it is undefined and calling it
 * throws (e.g. the "add provider" dialog's 继续 button silently did nothing on
 * http:// deployments). `crypto.getRandomValues` carries no such gate, which
 * is why it is the fallback rather than `Math.random`: same shape, still
 * unguessable. The `Math.random` tail is only for a runtime with no Web
 * Crypto at all. Mirrors `newCommandId` in contracts/parse/turn-command.ts.
 */
export function newUuid(): string {
  const webCrypto = globalThis.crypto;
  if (typeof webCrypto?.randomUUID === "function") return webCrypto.randomUUID();
  const bytes = new Uint8Array(16);
  if (typeof webCrypto?.getRandomValues === "function") {
    webCrypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i += 1) {
      bytes[i] = Math.floor(Math.random() * 256);
    }
  }
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0"));
  return [
    hex.slice(0, 4).join(""),
    hex.slice(4, 6).join(""),
    hex.slice(6, 8).join(""),
    hex.slice(8, 10).join(""),
    hex.slice(10, 16).join(""),
  ].join("-");
}
