/**
 * Native Web Crypto API decryptor matching `daily_log_reporter.crypto.encrypt_json_payload`.
 * Uses PBKDF2-HMAC-SHA256 + AES-256-GCM with zero external dependencies.
 */

function base64ToBytes(b64) {
  const binary = atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}

export async function decryptReportEnvelope(envelope, passphrase) {
  if (!envelope || envelope.encrypted !== true) {
    throw new Error("Invalid encrypted report envelope.");
  }
  if (!passphrase || !passphrase.trim()) {
    throw new Error("Please enter your vault passphrase.");
  }
  if (!globalThis.crypto || !globalThis.crypto.subtle) {
    throw new Error(
      "Web Crypto API is unavailable. Serve this site over HTTPS (GitHub Pages) or http://localhost."
    );
  }

  const encoder = new TextEncoder();
  const decoder = new TextDecoder("utf-8");

  const salt = base64ToBytes(envelope.salt);
  const iv = base64ToBytes(envelope.iv);
  const ciphertext = base64ToBytes(envelope.ciphertext);
  const iterations = Number(envelope.iterations) || 310000;

  const keyMaterial = await crypto.subtle.importKey(
    "raw",
    encoder.encode(passphrase),
    { name: "PBKDF2" },
    false,
    ["deriveKey"]
  );

  const aesKey = await crypto.subtle.deriveKey(
    {
      name: "PBKDF2",
      salt,
      iterations,
      hash: "SHA-256",
    },
    keyMaterial,
    { name: "AES-GCM", length: 256 },
    false,
    ["decrypt"]
  );

  try {
    const plaintextBuffer = await crypto.subtle.decrypt(
      { name: "AES-GCM", iv, tagLength: 128 },
      aesKey,
      ciphertext
    );
    return JSON.parse(decoder.decode(plaintextBuffer));
  } catch {
    throw new Error("Incorrect passphrase or corrupted report bundle.");
  }
}
