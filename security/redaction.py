from __future__ import annotations

import re
from collections import Counter

from engineering_intelligence.domain.models import RedactionFinding


class Redactor:
    PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
        ("PRIVATE_KEY", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----[\s\S]*?-----END (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"), "[PRIVATE_KEY_REDACTED]"),
        ("AWS_ACCESS_KEY", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"), "[AWS_ACCESS_KEY_REDACTED]"),
        ("GITLAB_TOKEN", re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}\b"), "[GITLAB_TOKEN_REDACTED]"),
        ("GENERIC_SECRET", re.compile(r"(?i)\b(api[_-]?key|client[_-]?secret|password|token)\s*[:=]\s*['\"]?([A-Za-z0-9_./+\-=]{10,})"), r"\1=[SECRET_REDACTED]"),
        ("EMAIL", re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I), "[EMAIL_REDACTED]"),
        ("UK_NINO", re.compile(r"\b(?!BG|GB|KN|NK|NT|TN|ZZ)[A-CEGHJ-PR-TW-Z]{2}\d{6}[A-D]\b", re.I), "[NINO_REDACTED]"),
        ("UK_SORT_ACCOUNT", re.compile(r"\b\d{2}[- ]?\d{2}[- ]?\d{2}\s+\d{8}\b"), "[BANK_DETAILS_REDACTED]"),
    ]

    PAN_CANDIDATE = re.compile(r"(?<!\d)(?:\d[ -]*?){13,19}(?!\d)")

    @staticmethod
    def _luhn(candidate: str) -> bool:
        digits = [int(char) for char in candidate if char.isdigit()]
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

    def redact(self, text: str) -> tuple[str, list[RedactionFinding]]:
        counts: Counter[str] = Counter()
        output = text
        for name, pattern, replacement in self.PATTERNS:
            output, count = pattern.subn(replacement, output)
            counts[name] += count

        def replace_pan(match: re.Match[str]) -> str:
            candidate = match.group(0)
            if self._luhn(candidate):
                counts["PAYMENT_CARD"] += 1
                return "[PAYMENT_CARD_REDACTED]"
            return candidate

        output = self.PAN_CANDIDATE.sub(replace_pan, output)
        return output, [RedactionFinding(category=name, count=count) for name, count in sorted(counts.items()) if count]
