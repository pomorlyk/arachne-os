from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import fcntl
import json
import os
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable
import uuid

from sqlalchemy.engine import make_url


active_mutation: ContextVar[Any] = ContextVar("arachne_active_mutation", default=None)
active_dirty_tracker: ContextVar[Any] = ContextVar("arachne_dirty_tracker", default=None)


def write_private_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        temporary.unlink(missing_ok=True)


class RuntimeWriterLease:
    """Keep a single aggregate writer for each SQLite database."""

    def __init__(self, database_url: str) -> None:
        from core.state_store_backend import select_state_store_backend

        self._handle = None
        if not select_state_store_backend(database_url).requires_writer_lease:
            return
        database = make_url(database_url).database
        if not database or database == ":memory:":
            return
        lock_path = Path(database).resolve().with_suffix(".runtime.lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        handle = lock_path.open("a+")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            handle.close()
            raise RuntimeError(
                "数据库已有运行实例，请连接现有服务，不能启动第二个 writer"
            ) from exc
        self._handle = handle

    def close(self) -> None:
        if self._handle is not None:
            fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
            self._handle.close()
            self._handle = None


@dataclass
class DirtyDomainTracker:
    transaction_id: str
    journal_path: Path
    before_domains: dict[str, Any] = field(default_factory=dict)
    hot_undo: dict[str, dict[str, Any]] = field(
        default_factory=lambda: {"nodes": {}, "tickets": {}, "leases": {}, "prokaryote": {}}
    )
    dirty_domains: set[str] = field(default_factory=set)
    workspace_dirty: bool = False
    stats: dict[str, int] = field(default_factory=lambda: {"full_scans": 0, "incremental_ops": 0, "wal_flushes": 0})

    def mark_domain(self, domain: str) -> None:
        self.dirty_domains.add(domain)

    def mark_workspace_dirty(self) -> None:
        self.workspace_dirty = True

    def record_hot_undo(self, table: str, key: str, before_row: Any) -> None:
        bucket = self.hot_undo.setdefault(table, {})
        if key not in bucket:
            bucket[key] = before_row
            self.dirty_domains.add(table)
            self.stats["incremental_ops"] += 1
            self.flush_wal()

    def to_wal_payload(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "format": "incremental_undo_v1",
            "transaction_id": self.transaction_id,
            "before_domains": self.before_domains,
            "hot_undo": self.hot_undo,
            "dirty_domains": sorted(self.dirty_domains),
            "workspace_dirty": self.workspace_dirty,
        }

    def flush_wal(self) -> None:
        write_private_json(self.journal_path, self.to_wal_payload())
        self.stats["wal_flushes"] += 1


@dataclass
class MutationResult:
    rollback: bool = False
    completed: asyncio.Event = field(default_factory=asyncio.Event)
    dirty_tracker: DirtyDomainTracker | None = None
    mode: str = "FULL_EPOCH"


class RuntimeTransactions:
    def __init__(self, runtime: Any) -> None:
        self.runtime = runtime
        self.lock = asyncio.Lock()
        self.journal = (
            Path(runtime.settings.sandbox_workspace_dir) / "runtime_transaction.json"
        )

    async def recover(self) -> None:
        if not self.journal.exists():
            return
        pending = json.loads(self.journal.read_text(encoding="utf-8"))
        if pending.get("schema_version") != 1:
            raise RuntimeError("运行事务恢复记录损坏，无法安全恢复工作区")
        fmt = pending.get("format", "full_epoch_v1")
        if fmt == "incremental_undo_v1":
            if not isinstance(pending.get("before_domains"), dict) or not isinstance(pending.get("hot_undo"), dict):
                raise RuntimeError("增量事务恢复记录损坏，无法安全恢复工作区")
            await self.runtime.restore_incremental_state(pending, preserve_security=False)
            if getattr(self.runtime, "auth_custody", None) is not None:
                self.runtime.auth_custody.invalidate_sessions()
        else:
            if not isinstance(pending.get("before"), dict):
                raise RuntimeError("运行事务恢复记录损坏，无法安全恢复工作区")
            await self.runtime.restore_runtime_state(
                pending["before"], preserve_security=False
            )
            self.runtime.auth_custody.invalidate_sessions()
            await self.runtime.sync_persistence()
        self.runtime.vault.append_event(
            event_kind="RUNTIME_MUTATION_RECOVERED",
            subtree_root_id="root",
            actor_slot_id="SYSTEM",
            payload={"transaction_id": pending["transaction_id"], "format": fmt},
        )
        self.journal.unlink()

    @asynccontextmanager
    async def scope(
        self,
        precheck: Callable[[], Awaitable[None]] | None = None,
        mode: str = "FULL_EPOCH",
    ) -> AsyncIterator[MutationResult]:
        existing = active_mutation.get()
        if existing is not None and existing[0] is self.runtime:
            if precheck is not None:
                await precheck()
            yield existing[1]
            return
        async with self.lock:
            if precheck is not None:
                await precheck()
            transaction_id = uuid.uuid4().hex
            if mode == "INCREMENTAL":
                before_domains = await self.runtime.capture_incremental_state()
                tracker = DirtyDomainTracker(
                    transaction_id=transaction_id,
                    journal_path=self.journal,
                    before_domains=before_domains,
                )
                tracker.flush_wal()
                result = MutationResult(dirty_tracker=tracker, mode="INCREMENTAL")
                token = active_mutation.set((self.runtime, result))
                tracker_token = active_dirty_tracker.set(tracker)
                try:
                    yield result
                    if result.rollback:
                        await self.runtime.restore_incremental_state(
                            tracker.to_wal_payload(), preserve_security=False
                        )
                    else:
                        await self.runtime.sync_incremental_persistence(tracker)
                    if result.rollback and getattr(self.runtime, "vault", None) is not None:
                        self.runtime.vault.append_event(
                            event_kind="TRANSACTION_ROLLED_BACK",
                            subtree_root_id="root",
                            actor_slot_id="SYSTEM",
                            payload={
                                "transaction_id": transaction_id,
                                "reason": "mutation_rollback",
                                "mode": "INCREMENTAL",
                            },
                        )
                except BaseException as exc:
                    result.rollback = True
                    await self.runtime.restore_incremental_state(
                        tracker.to_wal_payload(), preserve_security=False
                    )
                    if getattr(self.runtime, "vault", None) is not None:
                        self.runtime.vault.append_event(
                            event_kind="TRANSACTION_ROLLED_BACK",
                            subtree_root_id="root",
                            actor_slot_id="SYSTEM",
                            payload={
                                "transaction_id": transaction_id,
                                "reason": type(exc).__name__,
                                "mode": "INCREMENTAL",
                            },
                        )
                    self.journal.unlink(missing_ok=True)
                    raise
                finally:
                    active_dirty_tracker.reset(tracker_token)
                    active_mutation.reset(token)
                    result.completed.set()
                self.journal.unlink(missing_ok=True)
                if not result.rollback and self.runtime.connectors is not None:
                    await self.runtime.connectors.flush_outbox()
                return

            before = await self.runtime.capture_state()
            write_private_json(
                self.journal,
                {
                    "schema_version": 1,
                    "format": "full_epoch_v1",
                    "transaction_id": transaction_id,
                    "before": before,
                },
            )
            result = MutationResult(mode="FULL_EPOCH")
            token = active_mutation.set((self.runtime, result))
            try:
                yield result
                if result.rollback:
                    await self.runtime.restore_runtime_state(
                        before, preserve_security=False
                    )
                await self.runtime.sync_persistence()
                if result.rollback and getattr(self.runtime, "vault", None) is not None:
                    self.runtime.vault.append_event(
                        event_kind="TRANSACTION_ROLLED_BACK",
                        subtree_root_id="root",
                        actor_slot_id="SYSTEM",
                        payload={
                            "transaction_id": transaction_id,
                            "reason": "mutation_rollback",
                        },
                    )
            except BaseException as exc:
                result.rollback = True
                await self.runtime.restore_runtime_state(
                    before, preserve_security=False
                )
                await self.runtime.sync_persistence()
                if getattr(self.runtime, "vault", None) is not None:
                    self.runtime.vault.append_event(
                        event_kind="TRANSACTION_ROLLED_BACK",
                        subtree_root_id="root",
                        actor_slot_id="SYSTEM",
                        payload={
                            "transaction_id": transaction_id,
                            "reason": type(exc).__name__,
                        },
                    )
                self.journal.unlink(missing_ok=True)
                raise
            finally:
                active_mutation.reset(token)
                result.completed.set()
            self.journal.unlink(missing_ok=True)
            if not result.rollback and self.runtime.connectors is not None:
                await self.runtime.connectors.flush_outbox()
