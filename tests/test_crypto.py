"""Unit tests for Web Crypto compatible AES-256-GCM encryption module."""

from __future__ import annotations

import json
import pytest
from cryptography.exceptions import InvalidTag

from daily_log_reporter.crypto import decrypt_json_payload, encrypt_json_payload


def test_encrypt_decrypt_roundtrip_and_privacy():
    payload = {
        "schema_version": "1.0",
        "secret_note": "Confidential Client Alpha — 🚀 MBR sign-off",
        "items": [1, 2, 3],
    }
    passphrase = "correct-horse-battery-staple!"

    # Fast iteration count for unit tests; production uses DEFAULT_ITERATIONS (310,000)
    envelope = encrypt_json_payload(payload, passphrase, iterations=10_000)
    assert envelope["encrypted"] is True
    assert envelope["algorithm"] == "AES-256-GCM"
    assert envelope["kdf"] == "PBKDF2-SHA256"

    # Plaintext must never appear in serialized envelope
    serialized = json.dumps(envelope)
    assert "Client Alpha" not in serialized
    assert "Confidential" not in serialized

    # Second encryption produces distinct salt, IV, and ciphertext
    envelope2 = encrypt_json_payload(payload, passphrase, iterations=10_000)
    assert envelope["salt"] != envelope2["salt"]
    assert envelope["iv"] != envelope2["iv"]
    assert envelope["ciphertext"] != envelope2["ciphertext"]

    # Round-trip decrypt matches identically
    recovered = decrypt_json_payload(envelope, passphrase)
    assert recovered == payload


def test_wrong_passphrase_rejected():
    envelope = encrypt_json_payload({"hello": "world"}, "right-pass", iterations=5_000)
    with pytest.raises(InvalidTag):
        decrypt_json_payload(envelope, "wrong-pass")


def test_empty_passphrase_rejected():
    with pytest.raises(ValueError):
        encrypt_json_payload({"hello": "world"}, "")
