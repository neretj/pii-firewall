from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol


class MappingVaultProtocol(Protocol):
    """Methods every vault needs.

    A vault shared by several processes should also provide ``transaction()``, a
    context manager that excludes other writers, ``list_tenant_mappings()`` and
    ``list_tenant_expirations()``.
    """

    def put(self, tenant_id: str, case_id: str, thread_id: str, token: str, original: str, ttl_seconds: int | None = None) -> None:
        ...

    def get_case_mapping(self, tenant_id: str, case_id: str, thread_id: str) -> dict[str, str]:
        ...

    def forget_case(self, tenant_id: str, case_id: str, thread_id: str) -> int:
        ...

    def purge_expired(self) -> int:
        ...


@dataclass
class InMemoryMappingVault:
    # key: (tenant, case, thread) -> token -> original
    _store: dict[tuple[str, str, str], dict[str, str]] = field(default_factory=dict)
    # key: (tenant, case, thread) -> token -> unix expiry timestamp (None = no expiry)
    _expiry: dict[tuple[str, str, str], dict[str, int]] = field(default_factory=dict)
    _lock: Any = field(default_factory=threading.RLock, init=False, repr=False, compare=False)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Hold the vault while tokens are read, assigned and stored."""
        with self._lock:
            yield

    def put(self, tenant_id: str, case_id: str, thread_id: str, token: str, original: str, ttl_seconds: int | None = None) -> None:
        with self._lock:
            key = (tenant_id, case_id, thread_id)
            if key not in self._store:
                self._store[key] = {}
                self._expiry[key] = {}
            self._store[key][token] = original
            if ttl_seconds and ttl_seconds > 0:
                self._expiry[key][token] = int(time.time()) + ttl_seconds
            else:
                self._expiry[key].pop(token, None)

    def get_case_mapping(self, tenant_id: str, case_id: str, thread_id: str) -> dict[str, str]:
        with self._lock:
            self.purge_expired()
            return dict(self._store.get((tenant_id, case_id, thread_id), {}))

    def list_tenant_mappings(self, tenant_id: str) -> list[tuple[str, str, str, str]]:
        """Return ``(case_id, thread_id, token, original)`` for every live mapping."""
        with self._lock:
            self.purge_expired()
            return [
                (case_id, thread_id, token, original)
                for (tenant, case_id, thread_id), mapping in list(self._store.items())
                if tenant == tenant_id
                for token, original in list(mapping.items())
            ]

    def list_tenant_expirations(self, tenant_id: str) -> dict[tuple[str, str, str], int]:
        """Return ``(case_id, thread_id, token) -> unix time`` for mappings that expire."""
        with self._lock:
            return {
                (case_id, thread_id, token): expires_at
                for (tenant, case_id, thread_id), expiry in self._expiry.items()
                if tenant == tenant_id
                for token, expires_at in expiry.items()
            }

    def forget_case(self, tenant_id: str, case_id: str, thread_id: str) -> int:
        with self._lock:
            key = (tenant_id, case_id, thread_id)
            mapping = self._store.pop(key, {})
            self._expiry.pop(key, None)
            return len(mapping)

    def purge_expired(self) -> int:
        with self._lock:
            now = int(time.time())
            count = 0
            for key in list(self._store.keys()):
                expiry_map = self._expiry.get(key, {})
                store_map = self._store[key]
                expired = [t for t, exp in expiry_map.items() if exp <= now]
                for token in expired:
                    store_map.pop(token, None)
                    expiry_map.pop(token, None)
                    count += 1
            return count


@dataclass
class SQLiteMappingVault:
    """Persistent mapping vault with TTL support.

    Notes:
    - This class intentionally uses stdlib sqlite3 for zero external dependencies.
    - For production, prefer a managed database plus encryption-at-rest and KMS.
    """

    db_path: str
    # Seconds to wait for another process that is writing.
    busy_timeout: float = 30.0
    # Connection of the transaction open in each thread, if any.
    _active: Any = field(default_factory=threading.local, init=False, repr=False, compare=False)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        active = getattr(self._active, "conn", None)
        if active is not None:
            yield active
            return
        # isolation_level=None: each statement commits unless BEGIN is explicit.
        conn = sqlite3.connect(self.db_path, timeout=self.busy_timeout, isolation_level=None)
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Hold the vault while tokens are read, assigned and stored.

        Takes SQLite's write lock, so it also excludes other processes.
        """
        if getattr(self._active, "conn", None) is not None:
            yield
            return
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._active.conn = conn
            try:
                yield
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            else:
                conn.execute("COMMIT")
            finally:
                self._active.conn = None

    def __post_init__(self) -> None:
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS mapping_vault (
                    tenant_id TEXT NOT NULL,
                    case_id TEXT NOT NULL,
                    thread_id TEXT NOT NULL,
                    token TEXT NOT NULL,
                    original TEXT NOT NULL,
                    expires_at INTEGER,
                    PRIMARY KEY (tenant_id, case_id, thread_id, token)
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_mapping_expiry ON mapping_vault (expires_at)"
            )

    def put(self, tenant_id: str, case_id: str, thread_id: str, token: str, original: str, ttl_seconds: int | None = None) -> None:
        expires_at = int(time.time()) + ttl_seconds if ttl_seconds and ttl_seconds > 0 else None
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO mapping_vault (tenant_id, case_id, thread_id, token, original, expires_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(tenant_id, case_id, thread_id, token)
                DO UPDATE SET original = excluded.original, expires_at = excluded.expires_at
                """,
                (tenant_id, case_id, thread_id, token, original, expires_at),
            )

    def get_case_mapping(self, tenant_id: str, case_id: str, thread_id: str) -> dict[str, str]:
        self.purge_expired()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT token, original
                FROM mapping_vault
                WHERE tenant_id = ? AND case_id = ? AND thread_id = ?
                """,
                (tenant_id, case_id, thread_id),
            ).fetchall()
        return {token: original for token, original in rows}

    def list_tenant_mappings(self, tenant_id: str) -> list[tuple[str, str, str, str]]:
        """Return ``(case_id, thread_id, token, original)`` for every live mapping."""
        self.purge_expired()
        with self._connect() as conn:
            return conn.execute(
                "SELECT case_id, thread_id, token, original FROM mapping_vault WHERE tenant_id = ?",
                (tenant_id,),
            ).fetchall()

    def list_tenant_expirations(self, tenant_id: str) -> dict[tuple[str, str, str], int]:
        """Return ``(case_id, thread_id, token) -> unix time`` for mappings that expire."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT case_id, thread_id, token, expires_at
                FROM mapping_vault
                WHERE tenant_id = ? AND expires_at IS NOT NULL
                """,
                (tenant_id,),
            ).fetchall()
        return {(case_id, thread_id, token): expires for case_id, thread_id, token, expires in rows}

    def forget_case(self, tenant_id: str, case_id: str, thread_id: str) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                DELETE FROM mapping_vault
                WHERE tenant_id = ? AND case_id = ? AND thread_id = ?
                """,
                (tenant_id, case_id, thread_id),
            )
            return cur.rowcount

    def purge_expired(self) -> int:
        now = int(time.time())
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM mapping_vault WHERE expires_at IS NOT NULL AND expires_at <= ?",
                (now,),
            )
            return cur.rowcount
