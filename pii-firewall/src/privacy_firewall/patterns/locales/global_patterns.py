"""Global patterns applicable to all locales."""

import re
from ..catalog import EntityPattern
from ... import entity_types as ET


# =============================================================================
# EMAIL
# =============================================================================

GLOBAL_EMAIL = EntityPattern(
    entity_type=ET.EMAIL,
    locale="GLOBAL",
    pattern=re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    confidence=1.0,
    description="Email addresses (RFC 5322 simplified)",
)


# =============================================================================
# IP ADDRESSES
# =============================================================================

GLOBAL_IP_V4 = EntityPattern(
    entity_type=ET.IP_ADDRESS,
    locale="GLOBAL",
    pattern=re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"),
    confidence=0.9,
    description="IPv4 addresses",
)

GLOBAL_IP_V6 = EntityPattern(
    entity_type=ET.IP_ADDRESS,
    locale="GLOBAL",
    pattern=re.compile(r"\b(?:[0-9a-fA-F]{1,4}:){7}[0-9a-fA-F]{1,4}\b"),
    confidence=0.95,
    description="IPv6 addresses",
)

# Shortened with "::". The first group needs 3-4 characters, as in any public or
# private address, so that code such as "x[1::2]" does not match.
GLOBAL_IP_V6_SHORT = EntityPattern(
    entity_type=ET.IP_ADDRESS,
    locale="GLOBAL",
    pattern=re.compile(
        r"(?<![\w:.])(?=[a-fA-F:]*\d)[0-9a-fA-F]{3,4}(?::[0-9a-fA-F]{1,4}){0,6}::"
        r"(?:[0-9a-fA-F]{1,4}(?::[0-9a-fA-F]{1,4}){0,6})?(?![\w:])"
    ),
    confidence=0.95,
    description="IPv6 addresses shortened with ::",
)


# =============================================================================
# CREDIT CARD
# =============================================================================


def luhn_check(value: str) -> bool:
    """Return True if the digits in ``value`` satisfy the Luhn mod-10 checksum."""
    digits = [int(ch) for ch in value if ch.isdigit()]
    if len(digits) < 2:
        return False
    total = 0
    for idx, digit in enumerate(reversed(digits)):
        if idx % 2 == 1:
            doubled = digit * 2
            total += doubled - 9 if doubled > 9 else doubled
        else:
            total += digit
    return total % 10 == 0


GLOBAL_CREDIT_CARD = EntityPattern(
    entity_type=ET.CREDIT_CARD,
    locale="GLOBAL",
    pattern=re.compile(
        r"\b(?:(?:\d{4}[-\s]?){3}\d{4}|3[47]\d{2}[-\s]?\d{6}[-\s]?\d{5})\b"
    ),
    confidence=0.8,
    # In every supported language: next to one of these words, a number that fails
    # the checksum is still masked, because it may be a mistyped card.
    context_words=(
        "card", "credit", "visa", "mastercard", "amex", "discover",
        "tarjeta", "crédito", "credito", "carte", "crédit", "carta", "cartão", "cartao",
        "karte", "kaart",
    ),
    description="Credit card numbers (16 digits, or 15 for American Express, Luhn validated)",
    validator=luhn_check,
)


# =============================================================================
# IBAN
# =============================================================================

# Total length -> countries (SWIFT IBAN registry).
_IBAN_COUNTRIES = {
    15: "NO",
    16: "BE",
    18: "DK FI FK FO GL NL SD",
    19: "MK SI",
    20: "AT BA EE KZ LT LU MN XK",
    21: "CH HR LI LV",
    22: "BG BH CR DE GB GE IE ME RS VA",
    23: "AE GI IL IQ OM SO TL",
    24: "AD CZ ES MD PK RO SA SE SK TN VG",
    25: "LY PT ST",
    26: "IS TR",
    27: "BI DJ FR GR IT MC MR SM",
    28: "AL AZ BY CY DO GT HU LB NI PL SV",
    29: "BR EG PS QA UA",
    30: "JO KW MU",
    31: "MT SC",
    32: "LC",
    33: "RU",
}


def iban_check(value: str) -> bool:
    """Return True if ``value`` satisfies the ISO 7064 mod-97 checksum."""
    compact = re.sub(r"[^A-Za-z0-9]", "", value).upper()
    return int("".join(str(int(ch, 36)) for ch in compact[4:] + compact[:4]) or "0") % 97 == 1


# The locales have an IBAN pattern for their own country; this one finds the rest.
# "(?-i:" keeps it case-sensitive in Presidio, which ignores case by default.
GLOBAL_IBAN = EntityPattern(
    entity_type=ET.IBAN,
    locale="GLOBAL",
    pattern=re.compile(
        r"\b(?-i:"
        + "|".join(
            rf"(?:{countries.replace(' ', '|')})\d{{2}}(?:[ -]?[A-Z0-9]){{{length - 4}}}"
            for length, countries in _IBAN_COUNTRIES.items()
        )
        + r")\b"
    ),
    confidence=0.9,
    context_words=("iban",),
    description="IBAN of any country (checksum validated)",
    validator=iban_check,
)


# =============================================================================
# URL
# =============================================================================

GLOBAL_URL = EntityPattern(
    entity_type=ET.URL,
    locale="GLOBAL",
    pattern=re.compile(r"\b(?:https?|ftp)://[^\s/$.?#].[^\s]*\b", re.IGNORECASE),
    confidence=0.95,
    description="URLs (HTTP/HTTPS/FTP)",
)


# =============================================================================
# MAC ADDRESS
# =============================================================================

GLOBAL_MAC_ADDRESS = EntityPattern(
    entity_type=ET.MAC_ADDRESS,
    locale="GLOBAL",
    pattern=re.compile(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b"),
    confidence=0.9,
    description="MAC addresses",
)


# =============================================================================
# API KEYS / SECRETS
# =============================================================================

# JWT tokens — start with base64-encoded `{` (eyJ) and have 3 dot-separated parts
GLOBAL_JWT = EntityPattern(
    entity_type=ET.SECRET,
    locale="GLOBAL",
    pattern=re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b"),
    confidence=0.99,
    description="JSON Web Token (JWT) — three base64url parts",
)

# GitHub personal access tokens (classic ghp_, ghs_, gho_, ghr_, ghu_ prefixes)
GLOBAL_GITHUB_TOKEN = EntityPattern(
    entity_type=ET.SECRET,
    locale="GLOBAL",
    pattern=re.compile(r"\bgh[psorhtu]_[A-Za-z0-9]{36,}\b"),
    confidence=0.99,
    description="GitHub personal/fine-grained access token",
)

# OpenAI, Anthropic and compatible providers (sk-..., sk-proj-..., sk-ant-...)
GLOBAL_LLM_API_KEY = EntityPattern(
    entity_type=ET.SECRET,
    locale="GLOBAL",
    pattern=re.compile(r"(?<![\w-])sk-(?=[A-Za-z_-]*\d)[A-Za-z0-9_-]{20,}"),
    confidence=0.99,
    description="API keys of LLM providers (sk-…)",
)

# AWS Access Key ID — always AKIA prefix followed by 16 uppercase alphanumeric chars
GLOBAL_AWS_ACCESS_KEY = EntityPattern(
    entity_type=ET.SECRET,
    locale="GLOBAL",
    pattern=re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    confidence=1.0,
    description="AWS access key ID (AKIA…)",
)


# =============================================================================
# DOI  (Digital Object Identifier)
# Bibliographic reference — must NOT be anonymized in academic/health contexts.
# Format: 10.<registrant>/<suffix>
# Examples: 10.7417/CT.2025.5288  10.1016/j.cell.2024.01.001
# =============================================================================

GLOBAL_DOI = EntityPattern(
    entity_type=ET.DOI,
    locale="GLOBAL",
    pattern=re.compile(
        r"\b10\.\d{4,9}/[^\s\"'<>{}\[\]|\\^`]{1,200}",
        re.IGNORECASE,
    ),
    confidence=0.99,
    context_words=("doi", "doi.org", "https://doi.org"),
    description="DOI — Digital Object Identifier for academic publications",
)


# =============================================================================
# PMID  (PubMed identifier)
# Bibliographic reference — must NOT be anonymized in academic/health contexts.
# Format: pure numeric string of 1–8 digits, typically preceded by 'PMID'
# Examples: PMID: 41267587   PMID 41267587   pmid:41267587
# =============================================================================

GLOBAL_PMID = EntityPattern(
    entity_type=ET.PMID,
    locale="GLOBAL",
    pattern=re.compile(
        r"\bPMID[:\s]+\d{1,8}\b",
        re.IGNORECASE,
    ),
    confidence=0.99,
    context_words=("pmid", "pubmed", "ncbi"),
    description="PMID — PubMed identifier for biomedical literature",
)


# =============================================================================
# EXPORT
# =============================================================================

GLOBAL_PATTERNS = [
    GLOBAL_EMAIL,
    GLOBAL_IP_V4,
    GLOBAL_IP_V6,
    GLOBAL_IP_V6_SHORT,
    GLOBAL_CREDIT_CARD,
    GLOBAL_IBAN,
    GLOBAL_URL,
    GLOBAL_MAC_ADDRESS,
    GLOBAL_JWT,
    GLOBAL_GITHUB_TOKEN,
    GLOBAL_LLM_API_KEY,
    GLOBAL_AWS_ACCESS_KEY,
    GLOBAL_DOI,
    GLOBAL_PMID,
]
