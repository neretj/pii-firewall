# Changelog

All notable changes to PII Firewall are documented here. The project follows
[Semantic Versioning](https://semver.org/).

## [0.3.9] - 2026-12-27

### Detection

- Regex detection finds IBANs of any country in every language, American Express
  cards, IPv6 addresses shortened with `::`, and `sk-` API keys (OpenAI, Anthropic).

- With Presidio, a surname is no longer left in the text after a detected name
  (`Priya Patel` became `[PERSON_001] Patel`), nor the first name when two
  detections overlap (`Jane Smith v. Acme Corp`).

### Rehydration

- Values are restored when the model changes the case of a token, its zero
  padding or its spacing, or escapes it for Markdown (`[EMAIL\_001]`).
- Text inside a restored value is never replaced again.

## [0.3.8] - 2026-12-27

### Security

- Several processes can share a `SQLiteMappingVault`. They could assign the same
  token to two values and restore the wrong one. ([#11])
- Values are erased from the resolver's memory when their mapping expires, and
  not only from the vault. ([#12])

### Detection

- US, Portuguese and German phone numbers include the country prefix.
  Thanks to @elmehdibajji45-lang. ([#13])
- Regex detection checks card numbers with the Luhn checksum, so references with
  16 digits are not masked. Next to a word such as "card" or "tarjeta" they still
  are, in case the number is mistyped. Thanks to @elmehdibajji45-lang. ([#14])

### Playground

- No password by default. Set `PLAYGROUND_PASSWORD` to require one; it is now
  checked on the server and also protects the API routes. ([#15])
- `PII_FIREWALL_API_KEY` is sent to the backend. ([#16])

[#11]: https://github.com/neretj/pii-firewall/issues/11
[#12]: https://github.com/neretj/pii-firewall/issues/12
[#13]: https://github.com/neretj/pii-firewall/issues/13
[#14]: https://github.com/neretj/pii-firewall/issues/14
[#15]: https://github.com/neretj/pii-firewall/issues/15
[#16]: https://github.com/neretj/pii-firewall/issues/16

## [0.3.7] - 2026-12-27

### Security

- Two people no longer share a pseudonym because they share a surname or have
  similar names (`Ana Garcia` / `Bob Garcia`, `Mario Garcia` / `Maria Garcia`).
  The wrong name could be restored in the model response. ([#7])
- After a restart with `SQLiteMappingVault`, tokens were numbered from 001 again
  and overwrote stored mappings, so old responses were rehydrated with another
  person's data.
- `forget()` and `/api/forget` left the original values in the resolver's memory.
- Logs no longer include the analyzed text or the detected values.

### Fixed

- Automatic language detection always returned English, so only US and global
  patterns were applied to other languages.
- `pip install pii-firewall` works on its own again with the `regex` backend; it
  required langdetect and spaCy.
- The `presidio` backend failed when `transformers` was not installed. It now
  warns that medical terms are not detected and continues.
- A detected language whose spaCy model is missing falls back to the English
  model with a warning. An explicit `language=` still raises an error.
- The playground started with the `hybrid` backend, which the Docker image cannot
  run. It now starts with `presidio`.
- README examples showed names being anonymized by the `regex` backend, which
  does not detect names.

### Added

- Dutch locale: BSN, postal codes, phone numbers and IBAN. ([#1])
- `scripts/benchmark_backends.py` compares latency and detected entities. ([#4])
- Tests for streaming, persistence, language detection and the base install. ([#3])

### Changed

- Name matching is stricter. A one-letter difference in a given name now yields
  two tokens; titles, initials, accents and swapped letters still match.
- With automatic detection, US patterns run in addition to the detected locale.
- The playground uses Next.js 16 and React 19 (security updates).

[#1]: https://github.com/neretj/pii-firewall/issues/1
[#3]: https://github.com/neretj/pii-firewall/issues/3
[#4]: https://github.com/neretj/pii-firewall/issues/4
[#7]: https://github.com/neretj/pii-firewall/issues/7

## [0.3.6] - 2026-08-29

### Fixed

- PERSON entities introduced by an auxiliary or copular verb are no longer
  discarded (`My name is John Doe`, `I am Sarah Connor`, and equivalent
  patient/account-holder forms).
- The imperative-command false-positive filter remains active for phrases such
  as `Compare Ana Garcia with the baseline`.

### Tests

- Added regression coverage for anonymization, false-positive filtering and
  rehydration of introduced names.

## [0.3.5] - 2026-06-14

- Previous PyPI release.

[0.3.6]: https://github.com/neretj/pii-firewall/compare/v0.3.5...v0.3.6
[0.3.5]: https://github.com/neretj/pii-firewall/releases/tag/v0.3.5
