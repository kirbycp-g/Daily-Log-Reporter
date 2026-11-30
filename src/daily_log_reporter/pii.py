"""Active PII and secret redaction engine for prompts, LLM outputs, logs, and traces."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Pattern, Tuple


@dataclass
class RedactionResult:
    text: str
    redactions_count: int = 0
    categories: List[str] = field(default_factory=list)


# High-confidence credential / secret patterns (always redacted)
SECRET_PATTERNS: List[Tuple[str, Pattern[str], str]] = [
    (
        "PRIVATE_KEY",
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
            re.MULTILINE,
        ),
        "[REDACTED_PRIVATE_KEY]",
    ),
    (
        "GOOGLE_API_KEY",
        re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"),
        "[REDACTED_GOOGLE_API_KEY]",
    ),
    (
        "GITHUB_TOKEN",
        re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{22,}\b"),
        "[REDACTED_GITHUB_TOKEN]",
    ),
    (
        "AWS_ACCESS_KEY",
        re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
        "[REDACTED_AWS_KEY]",
    ),
    (
        "API_SECRET_TOKEN",
        re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}\b"),
        "[REDACTED_API_KEY]",
    ),
    (
        "BEARER_TOKEN",
        re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{20,}\b"),
        "Bearer [REDACTED_TOKEN]",
    ),
]

# High-sensitivity PII patterns (always redacted)
SENSITIVE_PII_PATTERNS: List[Tuple[str, Pattern[str], str]] = [
    (
        "SSN",
        re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b"),
        "[REDACTED_SSN]",
    ),
]

# Contact PII patterns (redacted by default; toggleable for domain flexibility)
CONTACT_PII_PATTERNS: List[Tuple[str, Pattern[str], str]] = [
    (
        "EMAIL",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[REDACTED_EMAIL]",
    ),
    (
        "PHONE",
        re.compile(
            r"(?<!\d)(?:\+?1[-.\s]?)?(?:\(\d{3}\)|\b\d{3})[-.\s]\d{3}[-.\s]\d{4}\b"
        ),
        "[REDACTED_PHONE]",
    ),
]

CREDIT_CARD_CANDIDATE_RE = re.compile(r"\b(?:\d[ -]*?){13,19}\b")


def _passes_luhn(digits: str) -> bool:
    if not digits.isdigit() or not (13 <= len(digits) <= 19):
        return False
    total = 0
    reverse = digits[::-1]
    for idx, ch in enumerate(reverse):
        n = int(ch)
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


class PIIRedactor:
    """Scrubs secrets, credentials, payment numbers, SSNs, and optional contact PII."""

    def __init__(self, redact_contact_pii: bool = True) -> None:
        self.redact_contact_pii = redact_contact_pii

    def redact_text(self, text: str) -> RedactionResult:
        if not text:
            return RedactionResult(text=text)

        current = text
        total_count = 0
        hit_categories: List[str] = []

        patterns = list(SECRET_PATTERNS) + list(SENSITIVE_PII_PATTERNS)
        if self.redact_contact_pii:
            patterns.extend(CONTACT_PII_PATTERNS)

        for cat, pattern, replacement in patterns:
            current, n = pattern.subn(replacement, current)
            if n > 0:
                total_count += n
                if cat not in hit_categories:
                    hit_categories.append(cat)

        # Luhn-verified credit card redaction to avoid false positives on timestamps/IDs
        cc_hits = 0

        def _replace_cc(match: re.Match[str]) -> str:
            nonlocal cc_hits
            digits = re.sub(r"[^0-9]", "", match.group(0))
            if _passes_luhn(digits):
                cc_hits += 1
                return "[REDACTED_CREDIT_CARD]"
            return match.group(0)

        current = CREDIT_CARD_CANDIDATE_RE.sub(_replace_cc, current)
        if cc_hits > 0:
            total_count += cc_hits
            hit_categories.append("CREDIT_CARD")

        return RedactionResult(
            text=current,
            redactions_count=total_count,
            categories=hit_categories,
        )

    def redact_value(self, value: Any) -> Tuple[Any, int, List[str]]:
        """Recursively redact strings inside dicts, lists, and tuples."""
        if isinstance(value, str):
            res = self.redact_text(value)
            return res.text, res.redactions_count, res.categories
        if isinstance(value, dict):
            total = 0
            cats: List[str] = []
            cleaned: Dict[Any, Any] = {}
            for k, v in value.items():
                cv, cnt, c_list = self.redact_value(v)
                cleaned[k] = cv
                total += cnt
                for c in c_list:
                    if c not in cats:
                        cats.append(c)
            return cleaned, total, cats
        if isinstance(value, list):
            total = 0
            cats = []
            cleaned_list = []
            for item in value:
                ci, cnt, c_list = self.redact_value(item)
                cleaned_list.append(ci)
                total += cnt
                for c in c_list:
                    if c not in cats:
                        cats.append(c)
            return cleaned_list, total, cats
        return value, 0, []


DEFAULT_REDACTOR = PIIRedactor(redact_contact_pii=True)
