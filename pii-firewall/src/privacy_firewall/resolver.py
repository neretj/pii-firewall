from __future__ import annotations

import heapq
import re
import threading
import time
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any


# Honorifics that are commonly written without a trailing period. Titles written
# with a period ("Dr.", "Prof.") are recognised structurally instead.
_BARE_TITLES = frozenset({"dr", "dra", "mr", "mrs", "ms", "sr", "sra", "prof"})

_TOKEN_RE = re.compile(r"\[(.+)_(\d+)\]")


def _normalize_name(value: str) -> str:
    """Normalize a name for comparison: lowercase, unaccented, without titles.

    Only a 2-4 letter abbreviation ending in a period ("Dr.", "Sra.", "Prof.")
    or a known bare title ("Dr", "Mrs") is dropped. A short word is *not* a
    title by itself: "Ana Garcia" and "Bob Garcia" are different people. A
    single letter plus period is an initial ("J. Smith") and is kept.
    """
    words = value.strip().split()
    while len(words) > 1:
        first = words[0]
        stem = first.rstrip(".")
        is_abbreviation = first.endswith(".") and stem.isalpha() and 2 <= len(stem) <= 4
        if is_abbreviation or stem.lower() in _BARE_TITLES:
            words.pop(0)
        else:
            break

    decomposed = unicodedata.normalize("NFKD", " ".join(words))
    kept = "".join(ch.lower() for ch in decomposed if ch.isalnum() or ch.isspace())
    return " ".join(kept.split())


def _levenshtein(a: str, b: str) -> int:
    """Calculate Levenshtein distance between two strings."""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        curr = [i]
        for j, cb in enumerate(b, start=1):
            cost = 0 if ca == cb else 1
            curr.append(min(curr[j - 1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def _is_initial_of(a: str, b: str) -> bool:
    return (len(a) == 1 or len(b) == 1) and a[:1] == b[:1]


def _is_abbreviation_match(abbrev: str, full: str) -> bool:
    """Check if ``abbrev`` is a shorter way of writing ``full``.

    Both arguments are normalized names. Examples:
        - "ana g" matches "ana garcia"
        - "a garcia" matches "ana garcia"
        - "ana" matches "ana garcia"

    Longer prefixes do not count: "Daniel Garcia" is not "Daniela Garcia".
    """
    abbrev_parts = abbrev.split()
    full_parts = full.split()
    if not abbrev_parts or len(abbrev_parts) > len(full_parts):
        return False
    return all(
        short == long or (len(short) == 1 and long.startswith(short))
        for short, long in zip(abbrev_parts, full_parts)
    )


def _same_name_part(a: str, b: str, *, is_given_name: bool) -> bool:
    """True if two name parts can be the same word (equal, initial or typo).

    A one-letter difference in a given name is usually another person (Mario /
    Maria, Ana / Eva), so only swapped letters ("Jonh") count as a typo there.
    Long surnames also tolerate one edit ("Gonzalez" / "Gonzales").
    """
    if a == b or _is_initial_of(a, b):
        return True
    if a[0] == b[0] and sorted(a) == sorted(b):
        return True
    return not is_given_name and min(len(a), len(b)) >= 6 and _levenshtein(a, b) == 1


def _are_different_people(a_norm: str, b_norm: str) -> bool:
    """True if two normalized names, neither short for the other, contradict."""
    a_parts, b_parts = a_norm.split(), b_norm.split()
    if len(a_parts) == len(b_parts):
        pairs = list(zip(a_parts, b_parts))
    elif min(len(a_parts), len(b_parts)) < 2:
        return True
    else:
        # Different lengths: a middle name or second surname may be missing.
        pairs = [(a_parts[0], b_parts[0]), (a_parts[-1], b_parts[-1])]
    return not all(
        _same_name_part(x, y, is_given_name=(i == 0)) for i, (x, y) in enumerate(pairs)
    )


def _extract_initials(name: str) -> str:
    """Extract initials from a name.
    
    Example: "Ana Garcia" -> "ag"
    """
    parts = name.split()
    return "".join(p[0].lower() for p in parts if p)


def _similarity_score(a: str, b: str) -> float:
    """Calculate similarity score between two names (0.0 to 1.0).
    
    Uses multiple signals:
    - Levenshtein distance
    - Abbreviation matching
    - Initial matching
    - Common tokens
    """
    a_norm = _normalize_name(a)
    b_norm = _normalize_name(b)
    
    # Exact match
    if a_norm == b_norm:
        return 1.0
    
    # Levenshtein-based similarity
    max_len = max(len(a_norm), len(b_norm))
    if max_len == 0:
        return 0.0
    
    lev_distance = _levenshtein(a_norm, b_norm)
    lev_similarity = 1.0 - (lev_distance / max_len)
    
    # Check abbreviation match
    abbrev_score = 0.0
    if _is_abbreviation_match(a_norm, b_norm) or _is_abbreviation_match(b_norm, a_norm):
        abbrev_score = 0.9
    elif _are_different_people(a_norm, b_norm):
        # Sharing a surname, or most letters, is not evidence of identity.
        # Merging two people is worse than giving one person two tokens: the
        # wrong name would be put back into the model response, silently.
        return 0.0
    
    # Check initial match
    initial_score = 0.0
    a_initials = _extract_initials(a_norm)
    b_initials = _extract_initials(b_norm)
    if a_initials == b_initials and len(a_initials) >= 2:
        initial_score = 0.7
    
    # Token overlap (for multi-word names)
    a_tokens = set(a_norm.split())
    b_tokens = set(b_norm.split())
    if a_tokens and b_tokens:
        common_tokens = a_tokens & b_tokens
        token_overlap = len(common_tokens) / max(len(a_tokens), len(b_tokens))
        # Boost if there's significant overlap
        if token_overlap > 0.5:
            lev_similarity = max(lev_similarity, token_overlap)
    
    # Return the highest score from all methods
    return max(lev_similarity, abbrev_score, initial_score)


_Conversation = tuple[str, str, str]  # tenant, case, thread
_Entry = tuple[tuple[str, str, str], str]  # memory key, token


@dataclass
class ContextualEntityResolver:
    """Advanced entity resolver with fuzzy matching and abbreviation support.
    
    Features:
    - Handles typos using Levenshtein distance
    - Matches abbreviations (e.g., "Ana G." → "Ana Garcia")
    - Tracks entity continuity across conversation turns
    - Configurable similarity thresholds
    """
    
    # key: (tenant, scope, entity_type) -> token -> canonical
    memory: dict[tuple[str, str, str], dict[str, str]] = field(default_factory=dict)
    
    # Next number per key. Kept apart from ``memory`` so that a number is never
    # reused after ``forget`` removes an entry.
    _next_index: dict[tuple[str, str, str], int] = field(default_factory=dict, init=False, repr=False)
    # entry -> conversation -> (expiry, longest form seen there). ``memory`` keeps
    # the longest form among the conversations that still use the entry.
    _uses: dict[_Entry, dict[_Conversation, tuple[float | None, str]]] = field(
        default_factory=dict, init=False, repr=False
    )
    # conversation -> its entries, for ``forget``.
    _origins: dict[_Conversation, set[_Entry]] = field(default_factory=dict, init=False, repr=False)
    # Heap of (expiry, entry, conversation), one item per use that expires.
    _expiring: list[tuple[float, _Entry, _Conversation]] = field(
        default_factory=list, init=False, repr=False
    )
    _lock: Any = field(default_factory=threading.RLock, init=False, repr=False, compare=False)

    # Similarity threshold for matching (0.0 to 1.0)
    # Higher = stricter matching, Lower = more fuzzy matching
    similarity_threshold: float = 0.75

    @staticmethod
    def _key(
        tenant_id: str, case_id: str, thread_id: str, entity_type: str, token_scope: str
    ) -> tuple[str, str, str]:
        if token_scope == "thread":
            scope = f"thread:{thread_id}"
        elif token_scope == "case":
            scope = f"case:{case_id}"
        elif token_scope == "tenant":
            scope = "tenant:*"
        else:
            raise ValueError(
                f"Invalid token_scope '{token_scope}'. "
                "Choose one of ['thread', 'case', 'tenant']"
            )
        return (tenant_id, scope, entity_type)

    @staticmethod
    def _canonical(entity_type: str, value: str) -> str:
        return _normalize_name(value) if entity_type == "PERSON" else value.lower().strip()

    def needs_seed(
        self, *, tenant_id: str, case_id: str, thread_id: str, entity_type: str, token_scope: str
    ) -> bool:
        """True until the given scope has been seeded or used."""
        return self._key(tenant_id, case_id, thread_id, entity_type, token_scope) not in self.memory

    def seed(
        self,
        rows: Iterable[tuple[str, str, str, str, float | None]],
        *,
        tenant_id: str,
        case_id: str,
        thread_id: str,
        entity_type: str,
        token_scope: str,
    ) -> None:
        """Load ``(case_id, thread_id, token, original, expires_at)`` rows of a vault.

        Without this, a new process would number tokens from 001 again and
        overwrite the mappings that conversations already stored.
        """
        key = self._key(tenant_id, case_id, thread_id, entity_type, token_scope)
        with self._lock:
            if key in self.memory:
                return
            self.memory[key] = {}
            highest = 0
            for row_case, row_thread, token, original, expires_at in rows:
                match = _TOKEN_RE.fullmatch(token)
                if match is None or match.group(1) != entity_type:
                    continue
                highest = max(highest, int(match.group(2)))
                canonical = self._canonical(entity_type, original)
                self._remember((key, token), (tenant_id, row_case, row_thread), canonical, expires_at)
            self._next_index[key] = highest + 1

    def _remember(
        self, entry: _Entry, conversation: _Conversation, canonical: str, expires_at: float | None
    ) -> None:
        """Record that a conversation uses an entry until ``expires_at`` (None: always)."""
        key, token = entry
        uses = self._uses.setdefault(entry, {})
        previous = uses.get(conversation)
        # Remember the fullest form: once "Ana" is known to be "Ana Garcia", a
        # later "Ana Lopez" must not match her token.
        if previous is not None and len(previous[1]) > len(canonical):
            canonical = previous[1]
        uses[conversation] = (expires_at, canonical)
        self._origins.setdefault(conversation, set()).add(entry)
        known = self.memory.setdefault(key, {})
        if len(canonical) > len(known.get(token, "")):
            known[token] = canonical
        # A later expiry reuses the item in the heap: see ``purge_expired``.
        if expires_at is not None and (
            previous is None or previous[0] is None or expires_at < previous[0]
        ):
            heapq.heappush(self._expiring, (expires_at, entry, conversation))

    def purge_expired(self) -> int:
        """Erase the values whose mappings have expired. Returns the number erased.

        Token numbers are not reused.
        """
        with self._lock:
            now = time.time()
            removed = 0
            while self._expiring and self._expiring[0][0] <= now:
                _, entry, conversation = heapq.heappop(self._expiring)
                uses = self._uses.get(entry, {})
                if conversation not in uses:
                    continue
                expires_at = uses[conversation][0]
                if expires_at is None:
                    continue
                if expires_at > now:
                    heapq.heappush(self._expiring, (expires_at, entry, conversation))
                    continue

                del uses[conversation]
                entries = self._origins[conversation]
                entries.discard(entry)
                if not entries:
                    del self._origins[conversation]
                key, token = entry
                if uses:
                    if token in self.memory[key]:
                        self.memory[key][token] = max((form for _, form in uses.values()), key=len)
                else:
                    del self._uses[entry]
                    if self.memory[key].pop(token, None) is not None:
                        removed += 1
            return removed

    def forget(self, *, tenant_id: str, case_id: str, thread_id: str) -> int:
        """Erase the values seen in a conversation. Returns the number erased.

        Token numbers are not reused, so mappings that other conversations keep
        in the vault stay valid.
        """
        with self._lock:
            removed = 0
            for entry in self._origins.pop((tenant_id, case_id, thread_id), set()):
                key, token = entry
                for conversation in self._uses.pop(entry, {}):
                    entries = self._origins.get(conversation)
                    if entries is not None:
                        entries.discard(entry)
                        if not entries:
                            del self._origins[conversation]
                if self.memory.get(key, {}).pop(token, None) is not None:
                    removed += 1
            return removed

    def resolve_token(
        self,
        *,
        tenant_id: str,
        case_id: str,
        thread_id: str,
        entity_type: str,
        value: str,
        token_scope: str = "tenant",
        thread_tokens: Mapping[str, str] | None = None,
        ttl_seconds: int | None = None,
    ) -> str:
        """Resolve an entity value to its canonical token.

        If the value matches an existing entity (by similarity), returns
        the existing token. Otherwise, creates a new token.

        ``thread_tokens`` is what the vault holds for this conversation. Another
        process may have written it, so it wins over this resolver's memory: a
        token stored there with a different value is never returned.

        The value is erased from memory ``ttl_seconds`` after its last use, like
        its mapping in the vault. Without a TTL it stays until ``forget``.
        """
        key = self._key(tenant_id, case_id, thread_id, entity_type, token_scope)
        canonical = self._canonical(entity_type, value)

        with self._lock:
            self.purge_expired()
            known = self.memory.setdefault(key, {})
            stored = self._unknown_thread_tokens(key, known, thread_tokens or {})
            token = self._find(entity_type, canonical, {**known, **stored})
            if token is None:
                # Use square brackets because LLM outputs and report templates
                # tend to preserve this delimiter more consistently than angle brackets.
                index = self._next_index.get(key, len(known) + 1)
                self._next_index[key] = index + 1
                token = f"[{entity_type}_{index:03d}]"
            elif token in stored:
                if token in known:
                    # The vault wins, but only here: other conversations keep
                    # the value this resolver gave to the token.
                    return token
                canonical = max(canonical, stored[token], key=len)
            expires_at = int(time.time()) + ttl_seconds if ttl_seconds and ttl_seconds > 0 else None
            self._remember((key, token), (tenant_id, case_id, thread_id), canonical, expires_at)
            return token

    def _unknown_thread_tokens(
        self, key: tuple[str, str, str], known: dict[str, str], thread_tokens: Mapping[str, str]
    ) -> dict[str, str]:
        """Tokens of a conversation that ``known`` lacks or has with another value.

        They are not remembered: the vault provides them again in every call.
        """
        entity_type = key[2]
        stored: dict[str, str] = {}
        for token, original in thread_tokens.items():
            match = _TOKEN_RE.fullmatch(token)
            if match is None or match.group(1) != entity_type:
                continue
            following = int(match.group(2)) + 1
            self._next_index[key] = max(self._next_index.get(key, len(known) + 1), following)
            canonical = self._canonical(entity_type, original)
            if (
                token not in known
                or self._find(entity_type, canonical, {token: known[token]}) is None
            ):
                stored[token] = canonical
        return stored

    def _find(self, entity_type: str, canonical: str, known: dict[str, str]) -> str | None:
        # Only PERSON is matched fuzzily, so that "John Smith", "J. Smith" and
        # "JOHN SMITH" share a pseudonym. Structurally similar values of any
        # other type (john.doe@ vs jane.doe@) must never share a token.
        if entity_type != "PERSON":
            return next((token for token, other in known.items() if other == canonical), None)

        best_score = 0.0
        best: list[str] = []
        for token, other in known.items():
            score = _similarity_score(canonical, other)
            if score < self.similarity_threshold or score < best_score:
                continue
            if score > best_score:
                best_score, best = score, []
            best.append(token)
        # "Ana" with both Ana Garcia and Ana Lopez known is ambiguous: do not guess.
        # Two tokens with the same name are one person numbered by two processes.
        return best[0] if len({known[token] for token in best}) == 1 else None
