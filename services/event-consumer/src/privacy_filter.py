"""
Privacy Filter - Filters and sanitizes browser telemetry events.

Blocks sensitive event types (e.g., AI interactions) from the analytics pipeline
and strips PII from allowed events before storage.
"""

import hashlib
import re
from typing import Any
from urllib.parse import urlparse


class PrivacyFilter:
    """Filters events by type and strips PII from allowed events."""

    # Event types that flow through to the analytics / ad pipeline.
    ALLOWED_EVENT_TYPES = frozenset({
        "page_view",
        "search",
        "navigation",
        "performance",
        "ad",
    })

    # Event types that are explicitly blocked from analytics.
    # AI content stays within ai-gateway, never goes to analytics/ad pipeline.
    BLOCKED_EVENT_TYPES = frozenset({
        "ai_interaction",
    })

    # Regex patterns for detecting email addresses.
    _EMAIL_RE = re.compile(
        r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}",
    )

    # Fields that may contain PII and should be checked/stripped.
    _PII_FIELDS = frozenset({
        "email",
        "user_email",
        "name",
        "full_name",
        "phone",
        "phone_number",
        "address",
        "ip_address",
        "ip",
    })

    def filter(self, event: dict[str, Any]) -> dict[str, Any] | None:
        """
        Filter a single event.

        Returns the sanitized event if allowed, or None if the event type is blocked.
        """
        event_type = event.get("event_type", "")

        # Block explicitly blocked types.
        if event_type in self.BLOCKED_EVENT_TYPES:
            return None

        # Also block unknown event types that aren't in the allowed set.
        if event_type not in self.ALLOWED_EVENT_TYPES:
            return None

        # Strip PII from the allowed event.
        return self._strip_pii(event)

    def _strip_pii(self, event: dict[str, Any]) -> dict[str, Any]:
        """
        Remove or hash PII fields from the event.

        - Removes known PII field names entirely.
        - Hashes email addresses found in string values.
        - Strips URL paths, keeping only the domain for analytics.
        """
        cleaned = {}

        for key, value in event.items():
            # Remove known PII fields.
            if key.lower() in self._PII_FIELDS:
                continue

            # Process nested payload dict.
            if key == "payload" and isinstance(value, dict):
                cleaned[key] = self._strip_pii_from_payload(value)
                continue

            # Sanitize string values.
            if isinstance(value, str):
                cleaned[key] = self._sanitize_string(key, value)
            else:
                cleaned[key] = value

        return cleaned

    def _strip_pii_from_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Strip PII from payload fields."""
        cleaned = {}

        for key, value in payload.items():
            # Remove known PII fields from payload.
            if key.lower() in self._PII_FIELDS:
                continue

            if isinstance(value, str):
                cleaned[key] = self._sanitize_string(key, value)
            elif isinstance(value, dict):
                cleaned[key] = self._strip_pii_from_payload(value)
            else:
                cleaned[key] = value

        return cleaned

    def _sanitize_string(self, key: str, value: str) -> str:
        """Sanitize a string value by hashing emails and truncating URLs."""
        # Hash any email addresses in the string.
        sanitized = self._EMAIL_RE.sub(self._hash_email_match, value)

        # For URL fields, keep only the domain.
        if key.lower() in ("url", "page_url", "referrer", "referrer_url", "target_url"):
            sanitized = self._domain_only(sanitized)

        return sanitized

    @staticmethod
    def _hash_email_match(match: re.Match) -> str:
        """Replace an email match with its SHA-256 hash."""
        email = match.group(0).lower()
        return hashlib.sha256(email.encode()).hexdigest()[:16]

    @staticmethod
    def _domain_only(url: str) -> str:
        """Extract only the domain from a URL, stripping the path for privacy."""
        try:
            parsed = urlparse(url)
            if parsed.scheme and parsed.netloc:
                return f"{parsed.scheme}://{parsed.netloc}"
        except Exception:
            pass
        return url
