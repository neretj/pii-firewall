"""Behaviour of the base install: no langdetect, spaCy, Presidio or FastAPI needed.

CI runs this module against the built wheel in an environment without extras.
"""
from __future__ import annotations

import logging
import sys
from importlib.resources import files

import pytest

from privacy_firewall import PrivacyFirewallSDK, SQLiteMappingVault, create_firewall
from privacy_firewall.resolver import ContextualEntityResolver

CTX = {"tenant_id": "t", "case_id": "c", "thread_id": "th", "actor_id": "a"}
SCOPE = {k: CTX[k] for k in ("tenant_id", "case_id", "thread_id")}


def _tokens(*names: str, threshold: float = 0.75) -> list[str]:
    resolver = ContextualEntityResolver(similarity_threshold=threshold)
    return [
        resolver.resolve_token(**SCOPE, entity_type="PERSON", value=name) for name in names
    ]


# ── Base install ───────────────────────────────────────────────────────────

def test_package_includes_py_typed():
    assert files("privacy_firewall").joinpath("py.typed").is_file()


def test_regex_backend_does_not_need_optional_packages(monkeypatch):
    for module in ("langdetect", "spacy", "presidio_analyzer"):
        monkeypatch.setitem(sys.modules, module, None)

    with pytest.warns(UserWarning, match="langdetect is not installed"):
        firewall = create_firewall()
    result = firewall.process(text="Mail ana@example.com, SSN 123-45-6789", context=CTX)

    assert result.sanitized_text == "Mail [EMAIL_001], SSN [SSN_001]"
    assert result.final_text == "Mail ana@example.com, SSN 123-45-6789"


def test_ner_backend_without_langdetect_explains_what_to_do(monkeypatch):
    monkeypatch.setitem(sys.modules, "langdetect", None)
    with pytest.raises(ImportError, match="langdetect"):
        create_firewall(detector_backend="presidio")


# ── Issue #7: one pseudonym per person ─────────────────────────────────────

@pytest.mark.parametrize("threshold", [0.75, 0.85])
@pytest.mark.parametrize(
    "first, second",
    [
        ("Ana Garcia", "Bob Garcia"),
        ("Ana Garcia", "Eva Garcia"),
        ("Mario Garcia", "Maria Garcia"),
        ("Daniel Garcia", "Daniela Garcia"),
        ("John Smith", "Joan Smith"),
        ("Ana Lopez", "Ana Gomez"),
        ("Ana Mar Garcia", "Ana Luz Garcia"),
        ("Mario", "Maria"),
    ],
)
def test_different_people_get_different_tokens(first, second, threshold):
    one, two = _tokens(first, second, threshold=threshold)
    assert one != two


@pytest.mark.parametrize(
    "names",
    [
        ("Dr. John Smith", "John Smith", "J. Smith", "JOHN SMITH", "John Q. Smith"),
        ("Dra Ana García", "Ana Garcia", "A. García", "Ana G.", "Ana"),
        ("John Smith", "Jonh Smith"),
        ("Ana Gonzalez", "Ana Gonzales"),
        ("Ana Garcia", "Ana Garcia Lopez"),
    ],
)
def test_variants_of_one_name_share_a_token(names):
    assert len(set(_tokens(*names))) == 1


def test_first_name_does_not_link_two_people():
    ana, ana_garcia, ana_lopez = _tokens("Ana", "Ana Garcia", "Ana Lopez")
    assert ana == ana_garcia != ana_lopez


def test_ambiguous_first_name_gets_its_own_token():
    garcia, lopez, ana = _tokens("Ana Garcia", "Ana Lopez", "Ana")
    assert len({garcia, lopez, ana}) == 3


# ── Forget and persistence ─────────────────────────────────────────────────

def test_forget_erases_values_from_the_resolver():
    firewall = create_firewall(language="en")
    first = firewall.anonymize(text="Mail ana@example.com", context=CTX).sanitized_text
    firewall.forget(**SCOPE)

    assert "ana@example.com" not in repr(firewall.resolver)
    # The number is not reused: other threads may still hold it in the vault.
    second = firewall.anonymize(text="Mail bob@example.com", context=CTX).sanitized_text
    assert (first, second) == ("Mail [EMAIL_001]", "Mail [EMAIL_002]")


@pytest.mark.parametrize("scope", ["tenant", "case", "thread"])
def test_restart_with_sqlite_vault_keeps_existing_mappings(tmp_path, scope):
    def new_process():
        return create_firewall(
            language="en", token_scope=scope, vault=SQLiteMappingVault(str(tmp_path / "v.db"))
        )

    ana = new_process().anonymize(text="Mail ana@example.com", context=CTX).sanitized_text
    firewall = new_process()
    bob = firewall.anonymize(text="Mail bob@example.com", context=CTX).sanitized_text

    assert ana != bob
    assert firewall.rehydrate(text=ana, context=CTX) == "Mail ana@example.com"
    assert firewall.rehydrate(text=bob, context=CTX) == "Mail bob@example.com"
    # The same value keeps its token across restarts.
    assert new_process().anonymize(text="Mail ana@example.com", context=CTX).sanitized_text == ana


def test_restart_with_a_vault_that_only_implements_the_protocol():
    class MinimalVault:
        def __init__(self):
            self.rows = {}

        def put(self, tenant_id, case_id, thread_id, token, original, ttl_seconds=None):
            self.rows.setdefault((tenant_id, case_id, thread_id), {})[token] = original

        def get_case_mapping(self, tenant_id, case_id, thread_id):
            return dict(self.rows.get((tenant_id, case_id, thread_id), {}))

        def forget_case(self, tenant_id, case_id, thread_id):
            return len(self.rows.pop((tenant_id, case_id, thread_id), {}))

        def purge_expired(self):
            return 0

    vault = MinimalVault()
    ana = create_firewall(language="en", vault=vault).anonymize(
        text="Mail ana@example.com", context=CTX
    )
    firewall = create_firewall(language="en", vault=vault)
    firewall.anonymize(text="Mail bob@example.com", context=CTX)
    assert firewall.rehydrate(text=ana.sanitized_text, context=CTX) == "Mail ana@example.com"


# ── Logs ───────────────────────────────────────────────────────────────────

def test_logs_do_not_contain_the_analyzed_text(caplog):
    caplog.set_level(logging.DEBUG)
    create_firewall(language="en").process(
        text="Mail ana@example.com, SSN 123-45-6789", context=CTX
    )
    assert caplog.records
    assert "ana@example.com" not in caplog.text
    assert "123-45-6789" not in caplog.text


# ── Issue #1: Dutch locale ─────────────────────────────────────────────────

@pytest.mark.parametrize(
    "value, entity_type",
    [
        ("123456782", "NATIONAL_ID"),
        ("1234.56.782", "NATIONAL_ID"),
        ("1012 AB", "POSTAL_CODE"),
        ("1012AB", "POSTAL_CODE"),
        ("06 12345678", "PHONE_NUMBER"),
        ("+31 6 12345678", "PHONE_NUMBER"),
        ("020-1234567", "PHONE_NUMBER"),
        ("NL91 ABNA 0417 1643 00", "IBAN"),
    ],
)
def test_dutch_identifiers(value, entity_type):
    firewall = create_firewall(language="nl")
    result = firewall.process(text=f"Gegevens: {value}.", context=CTX)
    assert result.sanitized_text == f"Gegevens: [{entity_type}_001]."
    assert result.final_text == f"Gegevens: {value}."


@pytest.mark.parametrize("text", ["Code 1234 SS", "Order 12345678", "Kamer 0123 AB"])
def test_dutch_patterns_ignore_other_numbers(text):
    assert create_firewall(language="nl").anonymize(text=text, context=CTX).sanitized_text == text


# ── Issue #3: streaming rehydration ────────────────────────────────────────

@pytest.mark.parametrize("size", [1, 3, 7, 1000])
def test_stream_rehydrates_tokens_split_across_chunks(size):
    sdk = PrivacyFirewallSDK.create(language="en", detector_backend="regex")
    prompts = []

    def llm(prompt: str):
        prompts.append(prompt)
        answer = f"Noted [not a token] {prompt} [EMAIL_"
        for i in range(0, len(answer), size):
            yield answer[i : i + size]

    text = "Write to ana@example.com and bob@example.com"
    output = "".join(sdk.secure_call_stream(text=text, context=CTX, llm_client=llm))

    assert "@" not in prompts[0] and prompts[0].count("[EMAIL_00") == 2
    assert output == f"Noted [not a token] {text} [EMAIL_"


def test_stream_is_incremental():
    """Text that cannot be part of a token is emitted before the model finishes."""
    sdk = PrivacyFirewallSDK.create(language="en", detector_backend="regex")
    produced = []

    def llm(prompt: str):
        for chunk in ("Hello ", "[EMAIL", "_001]", " bye"):
            produced.append(chunk)
            yield chunk

    stream = sdk.secure_call_stream(text="ana@example.com", context=CTX, llm_client=llm)
    assert next(stream) == "Hello "
    assert produced == ["Hello "]
    assert "".join(stream) == "ana@example.com bye"
