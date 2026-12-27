"""Regression tests for country-prefixed phone numbers in US, PT, and DE."""

import pytest

from privacy_firewall import create_firewall

CTX = {"tenant_id": "t", "case_id": "c", "thread_id": "th", "actor_id": "a"}


@pytest.mark.parametrize(
    ("locale", "text", "expected"),
    [
        ("en", "Tel +1 212-555-0147", "Tel [PHONE_NUMBER_001]"),
        ("en", "Tel +1-212-555-0147", "Tel [PHONE_NUMBER_001]"),
        ("en", "Tel +1 (212) 555-0147", "Tel [PHONE_NUMBER_001]"),
        ("pt", "Tel +351 912345678", "Tel [PHONE_NUMBER_001]"),
        ("de", "Tel +49 30 1234567", "Tel [PHONE_NUMBER_001]"),
    ],
)
def test_phone_country_prefix_is_included_in_redaction(locale: str, text: str, expected: str) -> None:
    fw = create_firewall(language=locale)
    result = fw.process(text=text, context=CTX)
    assert result.sanitized_text == expected
