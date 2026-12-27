"""Tests for EntityPattern.validator and Luhn credit card checksum validation."""

import pytest

from privacy_firewall import create_firewall
from privacy_firewall.patterns.locales.global_patterns import luhn_check
from privacy_firewall.profiles import get_preset_profile
from privacy_firewall.unified_detector import UnifiedDetectionEngine

CTX = {"tenant_id": "t", "case_id": "c", "thread_id": "th", "actor_id": "a"}


def test_luhn_check_accepts_valid_and_rejects_invalid() -> None:
    assert luhn_check("4111 1111 1111 1111")
    assert luhn_check("4532-0151-1283-0366")
    assert not luhn_check("1234 5678 9012 3456")
    assert not luhn_check("not-a-card")


def test_non_luhn_reference_without_card_context_is_not_masked() -> None:
    fw = create_firewall(language="en")
    result = fw.process(text="Order 1234 5678 9012 3456", context=CTX)
    assert result.sanitized_text == "Order 1234 5678 9012 3456"


def test_mistyped_card_with_context_lowers_confidence_but_is_not_ignored() -> None:
    detector = UnifiedDetectionEngine(profile=get_preset_profile("generic"))
    mistyped, _ = detector.detect("Card 1234 5678 9012 3456", language="en")
    valid, _ = detector.detect("Card 4111 1111 1111 1111", language="en")
    cc_mistyped = [e for e in mistyped if e.entity_type == "CREDIT_CARD"]
    cc_valid = [e for e in valid if e.entity_type == "CREDIT_CARD"]
    assert len(cc_mistyped) == 1
    assert len(cc_valid) == 1
    assert cc_mistyped[0].confidence < cc_valid[0].confidence

    fw = create_firewall(language="en")
    res_mistyped = fw.process(text="Card 1234 5678 9012 3456", context=CTX)
    assert "1234 5678 9012 3456" not in res_mistyped.sanitized_text

    res_valid = fw.process(text="Order 4532 0151 1283 0366", context=CTX)
    assert "4532 0151 1283 0366" not in res_valid.sanitized_text


@pytest.mark.parametrize(
    ("language", "word"),
    [("es", "Tarjeta"), ("fr", "Carte"), ("it", "Carta"), ("pt", "Cartão"), ("de", "Kreditkarte"), ("nl", "Kaart")],
)
def test_mistyped_card_is_masked_in_every_language(language: str, word: str) -> None:
    fw = create_firewall(language=language)
    result = fw.anonymize(text=f"{word} 1234 5678 9012 3456", context=CTX)
    assert "1234 5678 9012" not in result.sanitized_text
