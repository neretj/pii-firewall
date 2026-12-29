# PII Firewall

[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)
[![PyPI](https://img.shields.io/pypi/v/pii-firewall.svg)](https://pypi.org/project/pii-firewall/)
[![PyPI Downloads](https://static.pepy.tech/personalized-badge/pii-firewall?period=total&units=INTERNATIONAL_SYSTEM&left_color=BLACK&right_color=GREEN&left_text=downloads)](https://pepy.tech/projects/pii-firewall)
[![Open in Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/neretj/pii-firewall/blob/main/pii-firewall/docs/pii_firewall_demo.ipynb)

**Stop leaking PII into LLM APIs without breaking conversation context.**

PII Firewall intercepts sensitive data before it reaches OpenAI, Anthropic, or any model provider, then restores it transparently in the response.

![A message goes through PII Firewall: the name, email and SSN become tokens before the model receives them, and the real values return in the reply.](assets/how-it-works.gif)

<sub>Output of version 0.3.9 with the `healthcare` profile and Presidio. The model reply is an example.</sub>

```
User text  ──►  [ PII Firewall ]  ──►  Sanitized prompt  ──►  LLM
                      │                                          │
                 Secure vault                             Model response
                      │                                          │
                      └──────────  Re-hydrated reply  ◄─────────┘
```

Standard redaction breaks context — replacing `"John"` with `[REDACTED]` means the model can no longer refer to the person by name. PII Firewall uses a stateful **Detect → Anonymize → Rehydrate** flow so the LLM sees pseudonyms while the user gets real answers.

---

## Try it in 30 seconds (no ML models needed)

Use Python 3.10 or later. If you have multiple Python installations, run the install
and examples with the same interpreter (a virtual environment is recommended).

```bash
python --version
python -m pip install pii-firewall
```

If you are working from a Git checkout instead of the published package, follow
[the development setup](CONTRIBUTING.md#development-setup).

```python
from privacy_firewall import create_firewall

firewall = create_firewall("healthcare", detector_backend="regex", language="en")

result = firewall.secure_call(
    text="Patient jane@example.com, SSN 123-45-6789, diagnosed with hypertension.",
    context={
        "tenant_id": "hospital-001",
        "case_id":   "patient-123",
        "thread_id": "consultation-1",
        "actor_id":  "doctor-456",
    },
    llm_client=lambda prompt: f"Processed: {prompt}",  # your OpenAI/Anthropic call goes here
)

print(result.sanitized_text)  # Patient [EMAIL_001], SSN [SSN_001], diagnosed with hypertension.
print(result.final_text)      # Processed: Patient jane@example.com, SSN 123-45-6789, diagnosed with hypertension.
```

> **The `regex` backend does not detect people's names.** It finds values with a recognizable
> format (emails, phones, IDs, IBANs, cards). To anonymize names, use the Presidio setup below.

> **Note:** The package is published as `pii-firewall` on PyPI; the import namespace is `privacy_firewall`.

---

## Why PII Firewall?

| Problem | How PII Firewall handles it |
|---|---|
| `[REDACTED]` breaks LLM context | Reversible pseudonyms (`[PERSON_001]`, `[EMAIL_001]`) keep context intact |
| Different PII needs different treatment | 6 disposition actions: pseudonymize, mask, hash, generalize, redact, keep |
| Spanish/French/German/etc. IDs | Patterns for ES, US, FR, DE, IT, PT and NL, picked by automatic language detection |
| Hard to audit what left your system | Vault + GDPR right-to-forget + TTL |
| Streaming chat needs real-time protection | Rehydrates tokens on the fly |

---

## Quick start with real detection (Presidio)

```bash
python -m pip install "pii-firewall[presidio,langdetect]"
python -m spacy download en_core_web_sm
```

```python
from privacy_firewall import create_firewall

firewall = create_firewall("finance", detector_backend="presidio", language="en")

result = firewall.secure_call(
    text="John Doe paid with card 4111 1111 1111 4242, receipt to john@example.com.",
    context={"tenant_id": "acme", "case_id": "c1", "thread_id": "t1", "actor_id": "u1"},
    llm_client=lambda prompt: f"Processed: {prompt}",
)

print(result.sanitized_text)  # [PERSON_001] paid with card ***************4242, receipt to [EMAIL_001].
print(result.final_text)      # Processed: John Doe paid with card ***************4242, receipt to john@example.com.
```

Masked values such as card numbers are one-way: they are not restored in the response.

Without `language=`, the language is detected per message. Install the spaCy model of every
language you expect (`python -m spacy download es_core_news_sm`); names in a language whose model
is missing are looked up with the English one, and a warning tells you so.

### Pick your domain profile

| Profile | Behaviour |
|---|---|
| `healthcare` | Pseudonymizes patient identifiers; keeps diagnoses, medications, procedures |
| `finance` | Masks card numbers; pseudonymizes account numbers and IBANs; keeps amounts |
| `legal` | High anonymity; pseudonymizes party names; generalizes dates to month/year |
| `generic` | Balanced defaults for any use case |

---

## Real-world use cases

### Healthcare chatbot
A patient asks: *"I'm John Doe, born 1985-03-12, my SSN is 123-45-6789."*

The LLM receives: *"I'm [PERSON_001], born 1985, my SSN is [SSN_001]."*

The response is rehydrated before the user sees it.

### Fintech support automation
A support ticket contains IBANs, card numbers, and email addresses. The LLM summarizes the issue without ever seeing real account data.

### Legal document review
Party names, dates, and locations are pseudonymized so teams can run contract analysis through LLMs without exposing client data.

---

## Detection backends

| Backend | Install extra | Best for | Latency |
|---|---|---|---|
| `regex` | *(none)* | Structured IDs, emails, phones — zero dependencies | < 1 ms |
| `presidio` | `[presidio,langdetect]` | Named entities — recommended default | 50–200 ms |
| `hybrid` | `[presidio,langdetect,transformers]` | Regex + Presidio + transformers for maximum coverage | 50–250 ms |
| `gliner` | `[gliner]` | Zero-shot NER, no fine-tuning needed | 100–400 ms |
| `transformers` | `[transformers]` | Domain-specific models (biomedical, legal) | 100–500 ms |
| `opf` | `[opf]` | OpenAI Privacy Filter — token-level classifier | 50–200 ms |
| `nemotron` | `[opf]` | NVIDIA Nemotron fine-tune on OPF | 100–300 ms |

Latencies are indicative. Measure your own texts, on your own machine:

```bash
python pii-firewall/scripts/benchmark_backends.py regex presidio
```

---

## Documentation & links

- **[Full documentation](https://pii-firewall.com/documentation)**
- **[Interactive demo (Colab)](https://colab.research.google.com/github/neretj/pii-firewall/blob/main/pii-firewall/docs/pii_firewall_demo.ipynb)**
- **[Website](https://pii-firewall.com/)**
- **[PyPI package](https://pypi.org/project/pii-firewall/)**

---

## License

Apache 2.0. See [LICENSE](pii-firewall/LICENSE).
