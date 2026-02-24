"""PII anonymization and rehydration for LLM proxy requests.

Detects EMAIL, PHONE, CREDIT_CARD (Luhn), SSN, IPv4, IPv6.
Replaces with tagged placeholders before sending to LLM providers.
Rehydrates responses before returning to the user.

StreamRehydrator handles partial placeholders split across SSE chunks.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


@dataclass
class PIIMatch:
    """A single detected PII instance with its placeholder mapping."""

    category: str  # EMAIL, PHONE, CREDIT_CARD, SSN, IP
    original: str  # The actual PII value
    placeholder: str  # e.g., [EMAIL_1]
    start: int
    end: int


@dataclass
class PIIMap:
    """Bidirectional mapping between PII values and their placeholders."""

    _forward: dict[str, str] = field(default_factory=dict)  # original -> placeholder
    _reverse: dict[str, str] = field(default_factory=dict)  # placeholder -> original
    _counters: dict[str, int] = field(default_factory=dict)  # category -> next index

    def add(self, category: str, original: str) -> str:
        """Register a PII value and return its placeholder. Idempotent."""
        if original in self._forward:
            return self._forward[original]

        index = self._counters.get(category, 0) + 1
        self._counters[category] = index
        placeholder = f"[{category}_{index}]"

        self._forward[original] = placeholder
        self._reverse[placeholder] = original
        return placeholder

    def get_original(self, placeholder: str) -> str | None:
        return self._reverse.get(placeholder)

    @property
    def is_empty(self) -> bool:
        return len(self._forward) == 0


# Compiled regex patterns -- order matters (more specific patterns first)
_PII_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    # Credit cards: 13-19 digits with optional separators
    (
        "CREDIT_CARD",
        re.compile(r"\b(?:\d[ -]*?){13,19}\b"),
    ),
    # SSN: XXX-XX-XXXX
    (
        "SSN",
        re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    ),
    # Email addresses
    (
        "EMAIL",
        re.compile(r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b"),
    ),
    # Phone numbers: international and US formats
    (
        "PHONE",
        re.compile(
            r"(?:\+?\d{1,3}[-.\s]?)?\(?\d{2,4}\)?[-.\s]?\d{3,4}[-.\s]?\d{3,4}\b"
        ),
    ),
    # IPv4 addresses
    (
        "IP",
        re.compile(
            r"\b(?:(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\.){3}(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\b"
        ),
    ),
    # IPv6 addresses (simplified -- catches most common formats)
    (
        "IP",
        re.compile(r"\b(?:[0-9a-fA-F]{1,4}:){7}[0-9a-fA-F]{1,4}\b"),
    ),
]


class Anonymizer:
    """PII stripping and rehydration for LLM proxy requests.

    Runs synchronously -- PII detection is CPU-bound regex matching,
    not I/O-bound. At ~5us per pattern per KB of text, it adds negligible
    latency even for long conversations.
    """

    def anonymize_text(self, text: str, pii_map: PIIMap) -> str:
        """Strip all detectable PII from text, replacing with placeholders."""
        result = text
        all_matches: list[PIIMatch] = []

        for category, pattern in _PII_PATTERNS:
            for match in pattern.finditer(result):
                candidate = match.group().strip()
                # Skip very short matches that are likely false positives
                if category == "PHONE" and len(re.sub(r"\D", "", candidate)) < 7:
                    continue
                if category == "CREDIT_CARD" and not self._luhn_check(candidate):
                    continue
                all_matches.append(
                    PIIMatch(
                        category=category,
                        original=candidate,
                        placeholder="",  # assigned below
                        start=match.start(),
                        end=match.end(),
                    )
                )

        # Sort by position descending so replacements don't shift indices
        all_matches.sort(key=lambda m: m.start, reverse=True)

        # Deduplicate overlapping matches (keep the longer / more specific one)
        filtered: list[PIIMatch] = []
        occupied_end = float("inf")
        for m in all_matches:
            if m.end <= occupied_end:
                m.placeholder = pii_map.add(m.category, m.original)
                filtered.append(m)
                occupied_end = m.start

        for m in filtered:
            result = result[: m.start] + m.placeholder + result[m.end :]

        return result

    def anonymize_messages(
        self, messages: list[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], PIIMap]:
        """Anonymize all user messages in a conversation.

        System/assistant messages pass through unchanged.
        """
        pii_map = PIIMap()
        anonymized = []
        for msg in messages:
            if msg["role"] == "user":
                anonymized.append(
                    {
                        **msg,
                        "content": self.anonymize_text(msg["content"], pii_map),
                    }
                )
            else:
                anonymized.append(msg)
        return anonymized, pii_map

    def create_rehydrator(self, pii_map: PIIMap) -> StreamRehydrator:
        """Create a stateful rehydrator for processing streamed chunks.

        Returns a StreamRehydrator that buffers partial placeholders across
        chunk boundaries. Each call to rehydrator.feed(chunk) returns the
        safe-to-emit text with placeholders replaced.
        """
        return StreamRehydrator(pii_map)

    def rehydrate(self, text: str, pii_map: PIIMap) -> str:
        """Replace placeholders back with original PII values (non-streaming).

        For streaming use cases, use create_rehydrator() instead.
        """
        if pii_map.is_empty:
            return text

        def _replace(match: re.Match[str]) -> str:
            placeholder = match.group(0)
            original = pii_map.get_original(placeholder)
            return original if original is not None else placeholder

        return re.sub(r"\[[A-Z_]+_\d+\]", _replace, text)

    def strip_rehydration(self, text: str, pii_map: PIIMap) -> str:
        """Ensure no PII remains in text intended for caching.

        Re-anonymizes the text to catch any PII the LLM might have
        generated independently (e.g., hallucinated email addresses).
        """
        fresh_map = PIIMap()
        return self.anonymize_text(text, fresh_map)

    @staticmethod
    def _luhn_check(number_str: str) -> bool:
        """Validate credit card number using Luhn algorithm."""
        digits = [int(d) for d in re.sub(r"\D", "", number_str)]
        if len(digits) < 13:
            return False
        checksum = 0
        for i, d in enumerate(reversed(digits)):
            if i % 2 == 1:
                d *= 2
                if d > 9:
                    d -= 9
            checksum += d
        return checksum % 10 == 0


class StreamRehydrator:
    """Stateful rehydrator that handles partial placeholders across stream chunks.

    Problem: LLM tokens arrive in arbitrary chunks. A placeholder like [EMAIL_1]
    might be split as "[EMA" + "IL_1]" across two chunks. Naive regex replacement
    on each chunk would miss the split placeholder entirely.

    Solution: buffer any trailing text that looks like the start of a placeholder
    (begins with '[' but no closing ']'). Prepend it to the next chunk for matching.
    """

    _PLACEHOLDER_RE = re.compile(r"\[[A-Z_]+_\d+\]")

    def __init__(self, pii_map: PIIMap) -> None:
        self._pii_map = pii_map
        self._buffer = ""

    def feed(self, chunk: str) -> str:
        """Process a stream chunk. Returns text safe to emit to the client."""
        if self._pii_map.is_empty:
            return chunk

        # Prepend any buffered partial placeholder from the previous chunk
        text = self._buffer + chunk
        self._buffer = ""

        # Check if the text ends with a potential partial placeholder:
        # any '[' without a matching ']' after it
        last_bracket = text.rfind("[")
        if last_bracket != -1 and "]" not in text[last_bracket:]:
            # Buffer the potential partial placeholder for the next chunk
            self._buffer = text[last_bracket:]
            text = text[:last_bracket]

        # Replace complete placeholders with original PII values
        def _replace(match: re.Match[str]) -> str:
            placeholder = match.group(0)
            original = self._pii_map.get_original(placeholder)
            return original if original is not None else placeholder

        return self._PLACEHOLDER_RE.sub(_replace, text)

    def flush(self) -> str:
        """Flush any remaining buffered text (call at end of stream)."""
        remaining = self._buffer
        self._buffer = ""
        return remaining


__all__ = ["Anonymizer", "PIIMap", "PIIMatch", "StreamRehydrator"]
