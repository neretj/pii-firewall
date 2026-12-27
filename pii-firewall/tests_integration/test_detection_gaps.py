"""Global patterns, and tokens that a model writes back with small changes."""
from __future__ import annotations

import random

import pytest

from privacy_firewall import create_firewall
from privacy_firewall.anonymization_engine import rehydrate_stream, rehydrate_text

CTX = {"tenant_id": "t", "case_id": "c", "thread_id": "th", "actor_id": "a"}
LANGUAGES = ["en", "es", "fr", "de", "it", "pt", "nl"]


def _send(text, language="en"):
    return create_firewall(language=language).anonymize(text=text, context=CTX).sanitized_text


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize(
    ("value", "token"),
    [
        ("GB82 WEST 1234 5698 7654 32", "[IBAN_001]"),
        ("GB82WEST12345698765432", "[IBAN_001]"),
        ("BE68 5390 0754 7034", "[IBAN_001]"),
        ("ES91 2100 0418 4502 0005 1332", "[IBAN_001]"),
        ("FR14 2004 1010 0505 0001 3M02 606", "[IBAN_001]"),
        ("2001:db8::ff00:42:8329", "[IP_ADDRESS_001]"),
        ("fe80::1", "[IP_ADDRESS_001]"),
        ("sk-proj-abcdefghijklmnopqrstuvwx1234567890", "[SECRET_001]"),
        ("sk-ant-api03-AbCdEfGhIjKlMnOpQrSt_uv-12", "[SECRET_001]"),
    ],
)
def test_value_is_replaced_whole(language, value, token):
    assert _send(f"X {value} BIC, ok.", language) == f"X {token} BIC, ok."


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("value", ["3782 822463 10005", "378282246310005", "3714-496353-98431"])
def test_american_express_is_masked(language, value):
    sanitized = _send(f"X {value} ok", language)
    assert value[:-4] not in sanitized and "*" in sanitized


def test_mistyped_iban_next_to_its_name_is_replaced():
    assert _send("IBAN GB82 WEST 1234 5698 7654 33") == "IBAN [IBAN_001]"


@pytest.mark.parametrize(
    "text",
    [
        "x[1::2] and std::cout and abc::def",
        "at 12:30:45 today",
        "pip install scikit-learn, class sk-folding-cube-animation-wrapper",
        "task-a1b2c3d4e5f6-abcdefghijklmnop",
        "SE10 HOUSE NEAR THE OLD STATION ROAD",
    ],
)
def test_ordinary_text_is_not_changed(text):
    assert _send(text) == text


MAPPING = {
    "[EMAIL_001]": "ana@x.com",
    "[EMAIL_010]": "bob@x.com",
    "[NATIONAL_ID_002]": "X [EMAIL_001] \\1",
}


@pytest.mark.parametrize(
    "written",
    ["[EMAIL_001]", "[email_001]", "[Email_1]", "[ EMAIL_001 ]", r"[EMAIL\_001]", r"\[EMAIL\_001\]"],
)
def test_token_changed_by_the_model_is_restored(written):
    assert rehydrate_text(f"To **{written}**.", MAPPING) == "To **ana@x.com**."


def test_only_known_tokens_are_replaced_and_only_once():
    assert rehydrate_text(r"[national\_id_002]", MAPPING) == "X [EMAIL_001] \\1"
    text = r"[EMAIL_002] EMAIL_001 [1] [ ] [a_b] [EMAIL_²] \[x\] [see EMAIL_001]"
    assert rehydrate_text(text, MAPPING) == text
    assert rehydrate_text("A10 A1 [see A1]", {"A1": "x", "A10": "y"}) == "y x [see x]"


def test_stream_gives_the_same_result_as_the_whole_text():
    pieces = [
        "[EMAIL_001]", r"\[EMAIL\_010\]", "[email_1", "]", "[", "\\", " ", "[EMAIL_", "A1", "A10",
        "ABC", "[NATIONAL_ID_002]", "[x]", "é", "\n", "0", "B",
    ]
    mapping = {**MAPPING, "A1": "one", "A10": "ten", "ABC": "abc", "BC": "bc"}
    rng = random.Random(1)
    for _ in range(4000):
        text = "".join(rng.choices(pieces, k=8))
        chunks, rest = [], text
        while rest:
            size = rng.randint(1, 6)
            chunks.append(rest[:size])
            rest = rest[size:]
        assert "".join(rehydrate_stream(chunks, mapping)) == rehydrate_text(text, mapping), chunks


def test_stream_does_not_wait_for_text_that_is_not_a_token():
    assert list(rehydrate_stream(["see [the ", "list] ", "[EMA", "IL_001", "] ok"], MAPPING)) == [
        "see [the ", "list] ", "ana@x.com ok",
    ]
