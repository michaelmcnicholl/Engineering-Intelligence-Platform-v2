from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import PurePosixPath

_SENSITIVE_PATHS = [
    re.compile(r"(^|/)\.env($|\.)", re.I),
    re.compile(r"(^|/)(id_rsa|id_dsa|id_ed25519)(\.pub)?$", re.I),
    re.compile(r"\.(pem|p12|pfx|jks|keystore|key)$", re.I),
    re.compile(r"(^|/)(secrets?|credentials?)(\.|/|$)", re.I),
]

_PATTERNS = [
    ("PRIVATE_KEY", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----", re.S), "[PRIVATE_KEY_REDACTED]"),
    ("BEARER_TOKEN", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{16,}"), "Bearer [TOKEN_REDACTED]"),
    ("ASSIGNED_SECRET", re.compile(r"(?im)\b(password|passwd|secret|api[_-]?key|access[_-]?token|client[_-]?secret)\b\s*[:=]\s*['\"]?[^\s'\";,]{8,}"), "[ASSIGNED_SECRET_REDACTED]"),
    ("AWS_ACCESS_KEY", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"), "[AWS_ACCESS_KEY_REDACTED]"),
    ("EMAIL", re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I), "[EMAIL_REDACTED]"),
    ("UK_NINO", re.compile(r"\b(?!BG|GB|NK|KN|TN|NT|ZZ)[A-CEGHJ-PR-TW-Z]{2}\s?\d{2}\s?\d{2}\s?\d{2}\s?[A-D]\b", re.I), "[NINO_REDACTED]"),
    ("IBAN", re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b"), "[IBAN_REDACTED]"),
]

_PAN = re.compile(r"(?<!\d)(?:\d[ -]*?){13,19}(?!\d)")
_HIGH_ENTROPY = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9+/=_-]{32,}(?![A-Za-z0-9])")


def sensitive_path(path: str) -> bool:
    normal = str(PurePosixPath(path))
    return any(pattern.search(normal) for pattern in _SENSITIVE_PATHS)


def _luhn(value: str) -> bool:
    digits = [int(char) for char in value if char.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    parity = len(digits) % 2
    for index, digit in enumerate(digits):
        if index % 2 == parity:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


def _entropy(value: str) -> float:
    if not value:
        return 0.0
    counts = Counter(value)
    return -sum((count / len(value)) * math.log2(count / len(value)) for count in counts.values())


def redact(text: str) -> tuple[str, dict[str, int]]:
    output = text
    counts: Counter[str] = Counter()
    for category, pattern, replacement in _PATTERNS:
        output, count = pattern.subn(replacement, output)
        counts[category] += count

    def replace_pan(match: re.Match[str]) -> str:
        if _luhn(match.group(0)):
            counts["PAYMENT_CARD"] += 1
            return "[PAYMENT_CARD_REDACTED]"
        return match.group(0)

    output = _PAN.sub(replace_pan, output)

    def replace_entropy(match: re.Match[str]) -> str:
        value = match.group(0)
        if _entropy(value) >= 4.2 and any(c.isdigit() for c in value) and any(c.isalpha() for c in value):
            counts["HIGH_ENTROPY_SECRET"] += 1
            return "[HIGH_ENTROPY_SECRET_REDACTED]"
        return value

    output = _HIGH_ENTROPY.sub(replace_entropy, output)
    return output, dict(sorted((key, value) for key, value in counts.items() if value))
