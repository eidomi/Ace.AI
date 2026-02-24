"""Tests for PII anonymization and stream rehydration."""

import pytest
from ai_gateway.anonymizer import Anonymizer, PIIMap, StreamRehydrator


@pytest.fixture
def anonymizer():
    return Anonymizer()


class TestAnonymizer:
    def test_email_detection(self, anonymizer):
        pii_map = PIIMap()
        result = anonymizer.anonymize_text("Contact john@example.com please", pii_map)
        assert "[EMAIL_1]" in result
        assert "john@example.com" not in result

    def test_phone_detection(self, anonymizer):
        pii_map = PIIMap()
        result = anonymizer.anonymize_text("Call me at 555-123-4567", pii_map)
        assert "[PHONE_1]" in result
        assert "555-123-4567" not in result

    def test_multiple_pii_types(self, anonymizer):
        pii_map = PIIMap()
        text = "Email john@example.com or call 555-123-4567"
        result = anonymizer.anonymize_text(text, pii_map)
        assert "[EMAIL_1]" in result
        assert "[PHONE_1]" in result
        assert "john@example.com" not in result
        assert "555-123-4567" not in result

    def test_duplicate_pii_reuses_placeholder(self, anonymizer):
        pii_map = PIIMap()
        text = "john@example.com and again john@example.com"
        result = anonymizer.anonymize_text(text, pii_map)
        assert result.count("[EMAIL_1]") == 2
        assert "[EMAIL_2]" not in result

    def test_different_emails_get_different_placeholders(self, anonymizer):
        pii_map = PIIMap()
        text = "john@example.com and jane@example.com"
        result = anonymizer.anonymize_text(text, pii_map)
        assert "[EMAIL_1]" in result
        assert "[EMAIL_2]" in result

    def test_ipv4_detection(self, anonymizer):
        pii_map = PIIMap()
        result = anonymizer.anonymize_text("Server at 192.168.1.100", pii_map)
        assert "[IP_1]" in result
        assert "192.168.1.100" not in result

    def test_ssn_detection(self, anonymizer):
        pii_map = PIIMap()
        result = anonymizer.anonymize_text("SSN: 123-45-6789", pii_map)
        assert "[SSN_1]" in result
        assert "123-45-6789" not in result

    def test_credit_card_with_luhn(self, anonymizer):
        # 4532 0151 1283 0366 passes Luhn (spaced format avoids phone regex)
        pii_map = PIIMap()
        result = anonymizer.anonymize_text("Card: 4532 0151 1283 0366", pii_map)
        assert "[CREDIT_CARD_1]" in result

    def test_invalid_credit_card_rejected(self, anonymizer):
        # 1234567890123456 fails Luhn
        pii_map = PIIMap()
        result = anonymizer.anonymize_text("Not a card: 1234567890123456", pii_map)
        assert "[CREDIT_CARD_1]" not in result

    def test_no_pii_returns_unchanged(self, anonymizer):
        pii_map = PIIMap()
        text = "Hello, how are you today?"
        result = anonymizer.anonymize_text(text, pii_map)
        assert result == text
        assert pii_map.is_empty

    def test_rehydrate_restores_pii(self, anonymizer):
        pii_map = PIIMap()
        text = "Email john@example.com or call 555-123-4567"
        anonymized = anonymizer.anonymize_text(text, pii_map)
        rehydrated = anonymizer.rehydrate(anonymized, pii_map)
        assert "john@example.com" in rehydrated
        assert "555-123-4567" in rehydrated

    def test_anonymize_messages_only_affects_user(self, anonymizer):
        messages = [
            {"role": "system", "content": "You are helpful. Contact admin@system.com"},
            {"role": "user", "content": "My email is user@test.com"},
            {"role": "assistant", "content": "Got it, user@test.com"},
        ]
        anonymized, pii_map = anonymizer.anonymize_messages(messages)
        # System and assistant messages pass through unchanged
        assert "admin@system.com" in anonymized[0]["content"]
        assert "user@test.com" in anonymized[2]["content"]
        # Only user message is anonymized
        assert "[EMAIL_1]" in anonymized[1]["content"]
        assert "user@test.com" not in anonymized[1]["content"]


class TestPIIMap:
    def test_add_is_idempotent(self):
        pii_map = PIIMap()
        p1 = pii_map.add("EMAIL", "test@example.com")
        p2 = pii_map.add("EMAIL", "test@example.com")
        assert p1 == p2

    def test_get_original(self):
        pii_map = PIIMap()
        pii_map.add("EMAIL", "test@example.com")
        assert pii_map.get_original("[EMAIL_1]") == "test@example.com"

    def test_get_original_unknown(self):
        pii_map = PIIMap()
        assert pii_map.get_original("[EMAIL_99]") is None

    def test_is_empty(self):
        pii_map = PIIMap()
        assert pii_map.is_empty
        pii_map.add("EMAIL", "test@example.com")
        assert not pii_map.is_empty


class TestStreamRehydrator:
    def test_complete_placeholder_in_single_chunk(self):
        pii_map = PIIMap()
        pii_map.add("EMAIL", "test@example.com")
        rehydrator = StreamRehydrator(pii_map)
        result = rehydrator.feed("Your email is [EMAIL_1].")
        assert "test@example.com" in result

    def test_split_placeholder_across_chunks(self):
        pii_map = PIIMap()
        pii_map.add("EMAIL", "test@example.com")
        rehydrator = StreamRehydrator(pii_map)

        r1 = rehydrator.feed("Your email is [EMA")
        r2 = rehydrator.feed("IL_1] ok")
        combined = r1 + r2
        assert "test@example.com" in combined
        assert "[EMA" not in combined

    def test_no_pii_passthrough(self):
        pii_map = PIIMap()
        rehydrator = StreamRehydrator(pii_map)
        assert rehydrator.feed("Hello world") == "Hello world"

    def test_flush_returns_remaining_buffer(self):
        pii_map = PIIMap()
        pii_map.add("EMAIL", "test@example.com")
        rehydrator = StreamRehydrator(pii_map)
        r1 = rehydrator.feed("text [partial")
        remaining = rehydrator.flush()
        assert r1 == "text "
        assert remaining == "[partial"

    def test_multiple_placeholders_in_stream(self):
        pii_map = PIIMap()
        pii_map.add("EMAIL", "a@b.com")
        pii_map.add("PHONE", "555-1234567")
        rehydrator = StreamRehydrator(pii_map)

        r1 = rehydrator.feed("[EMAIL_1] and [PHO")
        r2 = rehydrator.feed("NE_1] done")
        combined = r1 + r2
        assert "a@b.com" in combined
        assert "555-1234567" in combined


class TestLuhnCheck:
    def test_valid_visa(self):
        assert Anonymizer._luhn_check("4532015112830366") is True

    def test_valid_mastercard(self):
        assert Anonymizer._luhn_check("5425233430109903") is True

    def test_invalid_number(self):
        assert Anonymizer._luhn_check("1234567890123456") is False

    def test_too_short(self):
        assert Anonymizer._luhn_check("123456") is False
