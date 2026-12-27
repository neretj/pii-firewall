"""Anonymization engine with disposition-based operators."""

from __future__ import annotations

import calendar as cal
import hashlib
import re
import time
from contextlib import nullcontext
from dataclasses import dataclass
from collections.abc import Iterable, Iterator
from typing import Any

from .types import Entity
from .profiles import DomainProfile, DispositionAction
from .resolver import ContextualEntityResolver
from .vault import MappingVaultProtocol


@dataclass
class AnonymizationResult:
    """Result of anonymization operation."""
    
    text: str
    replacements: list[dict]
    entities_processed: list[Entity]
    entities_kept: list[Entity]


class AnonymizationEngine:
    """Execute anonymization based on domain profile dispositions.

    Actions:
    - KEEP:         Pass through unchanged (domain-relevant data).
    - PSEUDONYMIZE: Replace with a reversible token stored in the vault
                    (e.g. [PERSON_001]).  Scope is set by profile.token_scope.
    - GENERALIZE:   Reduce precision (age 43 → 40-49, date → year/month).
                    One-way — no vault entry.
    - MASK:         Partial obscurement (card 4111…1111 → ****1111).
                    One-way.
    - HASH:         SHA-256 hex string — for analytics join-keys, not LLM use.
    - REDACT:       Irreversible removal — entity deleted from text entirely.
    """
    
    def __init__(
        self,
        profile: DomainProfile,
        resolver: ContextualEntityResolver,
        vault: MappingVaultProtocol,
        default_ttl_seconds: int = 86400,
    ):
        self.profile = profile
        self.resolver = resolver
        self.vault = vault
        self.default_ttl_seconds = default_ttl_seconds
    
    def anonymize(
        self,
        text: str,
        entities: list[Entity],
        context: dict,
    ) -> AnonymizationResult:
        """Anonymize text based on entity dispositions.
        
        Args:
            text: Original text
            entities: Detected entities (from UnifiedDetectionEngine)
            context: Context dict (tenant_id, case_id, thread_id, actor_id)
        
        Returns:
            AnonymizationResult
        """
        self.resolver.purge_expired()
        stores_tokens = any(
            disposition is not None and disposition.action == DispositionAction.PSEUDONYMIZE
            for disposition in (self.profile.get_disposition(e.entity_type) for e in entities)
        )
        if not stores_tokens:
            return self._anonymize(text, entities, context, {})

        # Reading the stored tokens and adding new ones must be a single step:
        # another process could otherwise assign the same token in between.
        transaction = getattr(self.vault, "transaction", None)
        with transaction() if callable(transaction) else nullcontext():
            thread_tokens = self.vault.get_case_mapping(
                context["tenant_id"], context["case_id"], context["thread_id"]
            )
            return self._anonymize(text, entities, context, dict(thread_tokens))

    def _anonymize(
        self,
        text: str,
        entities: list[Entity],
        context: dict,
        thread_tokens: dict[str, str],
    ) -> AnonymizationResult:
        replacements = []
        entities_processed = []
        entities_kept = []
        
        # Sort in reverse order so replacements don't shift offsets of later entities
        sorted_entities = sorted(entities, key=lambda e: e.start, reverse=True)

        anonymized = text

        for entity in sorted_entities:
            disposition = self.profile.get_disposition(entity.entity_type)

            if disposition is None:
                # No disposition — shouldn't happen after profile filtering
                continue

            action = disposition.action

            if action == DispositionAction.KEEP:
                entities_kept.append(entity)
                continue

            replacement_text = self._apply_action(
                entity=entity,
                action=action,
                parameters=disposition.parameters,
                context=context,
                thread_tokens=thread_tokens,
            )

            anonymized = anonymized[:entity.start] + replacement_text + anonymized[entity.end:]

            replacements.append({
                "entity_type": entity.entity_type,
                "source": entity.source,
                "from": entity.text,
                "to": replacement_text,
                "action": action.value,
                "start": entity.start,
                "end": entity.end,
            })
            
            entities_processed.append(entity)
        
        return AnonymizationResult(
            text=anonymized,
            replacements=list(reversed(replacements)),  # Reverse back to original order
            entities_processed=entities_processed,
            entities_kept=entities_kept,
        )
    
    def _apply_action(
        self,
        entity: Entity,
        action: DispositionAction,
        parameters: dict,
        context: dict,
        thread_tokens: dict[str, str],
    ) -> str:
        """Apply specific anonymization action to entity."""

        if action == DispositionAction.PSEUDONYMIZE:
            return self._pseudonymize(entity, context, parameters, thread_tokens)

        elif action == DispositionAction.GENERALIZE:
            return self._generalize(entity, context, parameters)

        elif action == DispositionAction.MASK:
            return self._mask(entity, parameters)

        elif action == DispositionAction.HASH:
            return self._hash(entity, parameters)

        elif action == DispositionAction.REDACT:
            return ""

        else:
            # Fallback: pseudonymize
            return self._pseudonymize(entity, context, parameters, thread_tokens)
    
    def _pseudonymize(
        self, entity: Entity, context: dict, parameters: dict, thread_tokens: dict[str, str]
    ) -> str:
        """Replace with a reversible placeholder token and store the mapping in the vault.

        Token scope (thread / case / tenant) is governed by the profile's
        ``token_scope`` field — not by the action name.  All cross-session /
        cross-thread consistency decisions belong to the caller via context.
        """
        ttl = parameters.get("ttl_seconds", self.default_ttl_seconds)
        self._seed_resolver(entity.entity_type, context, ttl)
        token = self.resolver.resolve_token(
            tenant_id=context["tenant_id"],
            case_id=context["case_id"],
            thread_id=context["thread_id"],
            entity_type=entity.entity_type,
            value=entity.text,
            token_scope=self.profile.token_scope,
            thread_tokens=thread_tokens,
            ttl_seconds=ttl,
        )
        thread_tokens[token] = entity.text

        self.vault.put(
            context["tenant_id"],
            context["case_id"],
            context["thread_id"],
            token,
            entity.text,
            ttl_seconds=ttl,
        )
        
        return token
    
    def _seed_resolver(self, entity_type: str, context: dict, ttl: int | None) -> None:
        """Load the tokens a persistent vault already holds, once per scope."""
        scope = {
            "tenant_id": context["tenant_id"],
            "case_id": context["case_id"],
            "thread_id": context["thread_id"],
            "entity_type": entity_type,
            "token_scope": self.profile.token_scope,
        }
        if not self.resolver.needs_seed(**scope):
            return

        list_mappings = getattr(self.vault, "list_tenant_mappings", None)
        if callable(list_mappings):
            rows = list_mappings(context["tenant_id"])
            # Case and thread ids are not part of a wider scope's key.
            if self.profile.token_scope == "case":
                rows = [row for row in rows if row[0] == context["case_id"]]
            elif self.profile.token_scope == "thread":
                rows = [row for row in rows if row[1] == context["thread_id"]]
        else:
            # Custom vaults may only implement MappingVaultProtocol.
            mapping = self.vault.get_case_mapping(
                context["tenant_id"], context["case_id"], context["thread_id"]
            )
            rows = [
                (context["case_id"], context["thread_id"], token, original)
                for token, original in mapping.items()
            ]

        list_expirations = getattr(self.vault, "list_tenant_expirations", None)
        if callable(list_expirations):
            expirations = list_expirations(context["tenant_id"])
            default = None
        else:
            # Unknown expiry: do not keep the value longer than a new one.
            expirations = {}
            default = int(time.time()) + ttl if ttl and ttl > 0 else None
        self.resolver.seed(
            [(*row, expirations.get(row[:3], default)) for row in map(tuple, rows)], **scope
        )

    def _generalize(self, entity: Entity, context: dict, parameters: dict) -> str:
        """Replace entity with a coarsened/generalized representation.

        GENERALIZE is intentionally one-way: the coarsened value (e.g., an age
        range or a year) is the final form seen by the LLM and the end user.
        No vault entry is created — there is nothing to rehydrate.

        Dispatch rules:
          - AGE → decade bucket (43 → 40-49)
          - DATE / DATE_TIME that looks like a calendar date → year or month/year
          - DATE_TIME that looks like an age → treated as AGE
          - Everything else (LOCATION, unknown types) → non-reversible label
            e.g. ``[LOCATION]``.  All distinct values collapse to the same
            label — specificity loss is intentional.
        """
        entity_type = entity.entity_type
        text = entity.text

        if entity_type == "AGE":
            return self._generalize_age(text, parameters)

        if entity_type in ("DATE", "DATE_TIME"):
            granularity = parameters.get("granularity") or parameters.get("level", "year")
            result = self._generalize_date(text, granularity)
            if result is not None:
                return result
            # Text looks like an age ("43 years old", "43 años") — treat as age
            age_result = self._generalize_age(text, {})
            if age_result != "[AGE]":
                return age_result

        # Non-reversible label for LOCATION and any unrecognised types.
        return f"[{entity_type}]"

    def _generalize_age(self, text: str, parameters: dict) -> str:
        """Return decade bucket for an age value, e.g., 43 → '40-49'."""
        m = re.search(r"\b(\d{1,3})\b", text)
        if not m:
            return "[AGE]"
        age = int(m.group(1))
        if not (0 <= age <= 130):
            return "[AGE]"
        bucket_size = parameters.get("bucket_size", 10)
        low = (age // bucket_size) * bucket_size
        high = low + bucket_size - 1
        return f"{low}-{high}"

    def _generalize_date(self, text: str, granularity: str) -> str | None:
        """Reduce date precision to year or month/year.

        Returns None when the text does not contain a recognisable calendar date
        (so the caller can try other generalization strategies).
        """
        # Must contain a 4-digit year in the range 1900-2099
        m = re.search(r"\b((?:19|20)\d{2})\b", text)
        if not m:
            return None
        year = m.group(1)

        if granularity == "year":
            return year

        month_map: dict[str, int] = {
            # English
            "january": 1, "february": 2, "march": 3, "april": 4,
            "may": 5, "june": 6, "july": 7, "august": 8,
            "september": 9, "october": 10, "november": 11, "december": 12,
            # Spanish
            "enero": 1, "febrero": 2, "marzo": 3, "abril": 4,
            "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
            "septiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12,
            # French
            "janvier": 1, "février": 2, "mars": 3, "avril": 4,
            "mai": 5, "juin": 6, "juillet": 7, "août": 8,
            "septembre": 9, "octobre": 10, "novembre": 11, "décembre": 12,
            # German
            "januar": 1, "februar": 2, "märz": 3,
            "juni": 6, "juli": 7, "september": 9, "oktober": 10, "dezember": 12,
            # Italian
            "gennaio": 1, "febbraio": 2, "marzo": 3, "aprile": 4,
            "maggio": 5, "giugno": 6, "luglio": 7, "agosto": 8,
            "settembre": 9, "ottobre": 10, "novembre": 11, "dicembre": 12,
            # Portuguese
            "janeiro": 1, "fevereiro": 2, "marco": 3, "abril": 4,
            "junho": 6, "julho": 7, "setembro": 9, "outubro": 10, "dezembro": 12,
        }
        text_lower = text.lower()
        for name, num in month_map.items():
            if name in text_lower:
                return f"{cal.month_abbr[num]} {year}"

        # Numeric: YYYY-MM[-DD]
        m2 = re.search(r"(?:19|20)\d{2}[/\-\.](\d{1,2})", text)
        if m2:
            num = int(m2.group(1))
            if 1 <= num <= 12:
                return f"{cal.month_abbr[num]} {year}"

        # Numeric: DD/MM/YYYY or MM/DD/YYYY — assume DD/MM (European)
        m3 = re.search(r"(\d{1,2})[/\-\.](\d{1,2})[/\-\.](?:19|20)\d{2}", text)
        if m3:
            num = int(m3.group(2))
            if 1 <= num <= 12:
                return f"{cal.month_abbr[num]} {year}"

        return year  # year-only fallback
    
    def _mask(self, entity: Entity, parameters: dict) -> str:
        """Partially obscure entity."""
        visible_start = parameters.get("visible_start", 0)
        visible_end = parameters.get("visible_end", 4)
        mask_char = parameters.get("mask_char", "*")

        text = entity.text

        if len(text) <= visible_start + visible_end:
            return mask_char * len(text)

        masked_count = len(text) - visible_start - visible_end
        
        result = (
            text[:visible_start] +
            mask_char * masked_count +
            (text[-visible_end:] if visible_end > 0 else "")
        )
        
        return result
    
    def _hash(self, entity: Entity, parameters: dict) -> str:
        """Hash entity value (deterministic, non-reversible)."""
        algorithm = parameters.get("algorithm", "sha256")
        salt = parameters.get("salt", "")
        value = entity.text + salt

        supported = {"sha256": hashlib.sha256, "sha512": hashlib.sha512}
        if algorithm not in supported:
            raise ValueError(
                f"Unsupported hash algorithm '{algorithm}'. "
                f"Supported: {sorted(supported)}"
            )
        hash_hex = supported[algorithm](value.encode()).hexdigest()
        length = parameters.get("length", 16)
        return f"[{entity.entity_type}_HASH_{hash_hex[:length]}]"
    
_TOKEN_RE = re.compile(r"\[(.+)_(\d+)\]")
# A token as a model may write it back: "[email_001]", "[ EMAIL_001 ]", "[EMAIL_1]"
# or, escaped for Markdown, "\\[EMAIL\\_001\\]".
_WRITTEN_TOKEN_RE = re.compile(r"\\?\[ ?([^\[\]\n]{1,120}?) ?\\?\]")
_OPEN_TOKEN_RE = re.compile(r"\\?\[ ?([^\[\]\n]*)\Z")


class _Rehydrator:
    """Replaces the tokens of a mapping in one pass over the text."""

    def __init__(self, mapping: dict[str, str]) -> None:
        self._mapping = mapping
        self._numbered: dict[tuple[str, int], str] = {}
        # Keys of a caller's own mapping may have any form: they must match exactly.
        other: list[str] = []
        for token, original in mapping.items():
            match = _TOKEN_RE.fullmatch(token)
            if match:
                self._numbered[(match.group(1).upper(), int(match.group(2)))] = original
            elif token:
                other.append(token)
        self._types = {entity_type + "_" for entity_type, _ in self._numbered}
        self._other = sorted(other, key=len, reverse=True)
        self._other_re = re.compile("|".join(map(re.escape, self._other))) if other else None

    def replace(self, text: str) -> str:
        parts: list[str] = []
        end = 0
        for match in _WRITTEN_TOKEN_RE.finditer(text):
            original = self._original(match)
            if original is not None:
                parts += [self._replace_other(text[end:match.start()]), original]
                end = match.end()
        return "".join(parts) + self._replace_other(text[end:])

    def _original(self, match: re.Match[str]) -> str | None:
        exact = self._mapping.get(match.group(0))
        if exact is not None:
            return exact
        entity_type, _, number = match.group(1).replace("\\", "").rpartition("_")
        if not (number.isascii() and number.isdigit()):
            return None
        return self._numbered.get((entity_type.upper(), int(number)))

    def _replace_other(self, text: str) -> str:
        if self._other_re is None:
            return text
        return self._other_re.sub(lambda match: self._mapping[match.group(0)], text)

    def settled(self, text: str) -> int:
        """Length of the start of ``text`` that later chunks cannot change."""
        cut = len(text)
        match = _OPEN_TOKEN_RE.search(text)
        if match and self._may_become_token(match.group(1)):
            cut = match.start()
        elif text.endswith("\\"):
            cut -= 1  # It may escape the bracket of the next token.
        if self._other_re is not None:
            for start in range(max(0, len(text) - len(self._other[0]) + 1), cut):
                tail = text[start:]
                if any(len(key) > len(tail) and key.startswith(tail) for key in self._other):
                    cut = start
                    break
            for match in self._other_re.finditer(text):
                if match.start() < cut < match.end():
                    cut = match.start()
        return cut

    def _may_become_token(self, body: str) -> bool:
        written = body.replace("\\", "").rstrip(" ").upper()
        return any(
            entity_type.startswith(written)
            or (
                written.startswith(entity_type)
                and re.fullmatch(r"\d{1,12}", written[len(entity_type):]) is not None
            )
            for entity_type in self._types
        )


def rehydrate_text(text: str, mapping: dict[str, str]) -> str:
    """Restore original entities from anonymized text.

    Accepts the small changes that models make to a token: case, zero padding,
    spaces inside the brackets and Markdown escapes.

    Args:
        text: Anonymized text (with tokens like [PERSON_001])
        mapping: Map of token → original value

    Returns:
        Text with original values restored
    """
    return _Rehydrator(mapping).replace(text)


def rehydrate_stream(chunks: Iterable[str], mapping: dict[str, str]) -> Iterator[str]:
    """Restore original entities from streamed anonymized chunks.

    Emits text as soon as it cannot be part of a token split between chunks.
    The result is the same as ``rehydrate_text`` on the whole text.
    """
    rehydrator = _Rehydrator(mapping)
    buffer = ""
    for chunk in chunks:
        buffer += str(chunk)
        cut = rehydrator.settled(buffer)
        if cut:
            yield rehydrator.replace(buffer[:cut])
            buffer = buffer[cut:]

    if buffer:
        yield rehydrator.replace(buffer)
