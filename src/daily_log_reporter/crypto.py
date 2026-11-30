"""Client-side compatible AES-256-GCM encryption using PBKDF2-HMAC-SHA256.

Produces a compact JSON envelope directly decryptable by the browser's
native Web Crypto API (`window.crypto.subtle`) with zero external JS libraries.
"""

from __future__ import annotations

import base64
import json
import os
from typing import Any, Dict

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

DEFAULT_ITERATIONS = 310_000
SALT_BYTES = 16
IV_BYTES = 12
KEY_BYTES = 32  # AES-256
ENVELOPE_VERSION = 1


def _derive_key(passphrase: str, salt: bytes, iterations: int) -> bytes:
    if not passphrase:
        raise ValueError("Passphrase must be a non-empty string.")
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=KEY_BYTES,
        salt=salt,
        iterations=iterations,
    )
    return kdf.derive(passphrase.encode("utf-8"))


def encrypt_json_payload(
    payload: Dict[str, Any],
    passphrase: str,
    iterations: int = DEFAULT_ITERATIONS,
) -> Dict[str, Any]:
    """Serialize `payload` to UTF-8 JSON and encrypt it with AES-256-GCM."""
    salt = os.urandom(SALT_BYTES)
    iv = os.urandom(IV_BYTES)
    key = _derive_key(passphrase, salt, iterations)

    plaintext = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ciphertext = AESGCM(key).encrypt(iv, plaintext, None)

    return {
        "version": ENVELOPE_VERSION,
        "encrypted": True,
        "algorithm": "AES-256-GCM",
        "kdf": "PBKDF2-SHA256",
        "iterations": iterations,
        "salt": base64.b64encode(salt).decode("ascii"),
        "iv": base64.b64encode(iv).decode("ascii"),
        "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
    }


def decrypt_json_payload(envelope: Dict[str, Any], passphrase: str) -> Dict[str, Any]:
    """Decrypt an AES-256-GCM envelope created by `encrypt_json_payload`."""
    if not envelope.get("encrypted"):
        raise ValueError("Input envelope is not marked as encrypted.")
    if envelope.get("version") != ENVELOPE_VERSION:
        raise ValueError(f"Unsupported encryption envelope version: {envelope.get('version')}")

    iterations = int(envelope["iterations"])
    salt = base64.b64decode(envelope["salt"])
    iv = base64.b64decode(envelope["iv"])
    ciphertext = base64.b64decode(envelope["ciphertext"])

    key = _derive_key(passphrase, salt, iterations)
    plaintext = AESGCM(key).decrypt(iv, ciphertext, None)
    return json.loads(plaintext.decode("utf-8"))
