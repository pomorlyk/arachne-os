"""Unified StateStoreBackend abstraction: zero-config SQLite WAL + PostgreSQL multi-tenant partitioning."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class StateStoreBackend(ABC):
    """Dialect-neutral storage capabilities and concurrency strategy for Arachne-OS."""

    def __init__(self, db_url: str, *, workspace_id: str = "default") -> None:
        self.db_url = db_url
        self.workspace_id = workspace_id

    @property
    @abstractmethod
    def backend_name(self) -> str:
        ...

    @property
    @abstractmethod
    def dialect(self) -> str:
        ...

    @property
    @abstractmethod
    def supports_concurrent_writers(self) -> bool:
        ...

    @property
    @abstractmethod
    def requires_writer_lease(self) -> bool:
        ...

    @abstractmethod
    def connection_pragmas(self) -> tuple[str, ...]:
        ...

    @abstractmethod
    def workspace_lock_sql(self) -> str:
        ...

    @abstractmethod
    def generate_partitioned_schema_sql(self) -> str:
        ...

    def status_summary(self) -> dict[str, Any]:
        return {
            "backend_name": self.backend_name,
            "dialect": self.dialect,
            "workspace_id": self.workspace_id,
            "supports_concurrent_writers": self.supports_concurrent_writers,
            "requires_writer_lease": self.requires_writer_lease,
        }


class SQLiteStateStoreBackend(StateStoreBackend):
    """Default zero-configuration single-node SQLite WAL backend."""

    @property
    def backend_name(self) -> str:
        return "SQLiteStateStore"

    @property
    def dialect(self) -> str:
        return "sqlite"

    @property
    def supports_concurrent_writers(self) -> bool:
        return False

    @property
    def requires_writer_lease(self) -> bool:
        return True

    def connection_pragmas(self) -> tuple[str, ...]:
        return (
            "PRAGMA journal_mode=WAL;",
            "PRAGMA synchronous=NORMAL;",
            "PRAGMA busy_timeout=5000;",
        )

    def workspace_lock_sql(self) -> str:
        return "BEGIN IMMEDIATE;"

    def generate_partitioned_schema_sql(self) -> str:
        return "-- SQLite single-workspace local mode uses indexed subtree_root_id & RuntimeWriterLease."


class PostgresPartitionedStateStoreBackend(StateStoreBackend):
    """Multi-tenant PostgreSQL backend partitioned by workspace_id with advisory transaction locks."""

    _PARTITIONED_TABLES: tuple[str, ...] = (
        "spider_nodes",
        "work_tickets",
        "borrowed_leases",
        "unit_slots",
        "employee_profiles",
        "capability_balls",
        "prokaryote_state",
        "connector_dead_letters",
    )

    @property
    def backend_name(self) -> str:
        return "PostgresPartitionedStateStore"

    @property
    def dialect(self) -> str:
        return "postgresql"

    @property
    def supports_concurrent_writers(self) -> bool:
        return True

    @property
    def requires_writer_lease(self) -> bool:
        return False

    def connection_pragmas(self) -> tuple[str, ...]:
        return ("SET LOCAL lock_timeout = '5000ms';",)

    def workspace_lock_sql(self) -> str:
        return "SELECT pg_advisory_xact_lock(hashtext(:workspace_id));"

    def generate_partitioned_schema_sql(self) -> str:
        stmts: list[str] = []
        for tbl in self._PARTITIONED_TABLES:
            stmts.append(
                f"ALTER TABLE IF EXISTS {tbl} ADD COLUMN IF NOT EXISTS workspace_id VARCHAR(128) NOT NULL DEFAULT 'default';"
            )
            stmts.append(
                f"CREATE INDEX IF NOT EXISTS idx_{tbl}_ws_partition ON {tbl} (workspace_id);"
            )
        stmts.append(
            "CREATE TABLE IF NOT EXISTS connector_dead_letters ("
            "dispatch_id VARCHAR(128) NOT NULL, "
            "workspace_id VARCHAR(128) NOT NULL DEFAULT 'default', "
            "card_id VARCHAR(128) NOT NULL, "
            "connector_type VARCHAR(64) NOT NULL, "
            "status VARCHAR(32) NOT NULL, "
            "payload_json TEXT NOT NULL, "
            "PRIMARY KEY (workspace_id, dispatch_id)"
            ") PARTITION BY LIST (workspace_id);"
        )
        return "\n".join(stmts)


def select_state_store_backend(db_url: str, *, workspace_id: str = "default") -> StateStoreBackend:
    """Auto-select SQLite or multi-tenant PostgreSQL backend from database URL prefix."""
    normalized = str(db_url or "").strip().lower()
    if normalized.startswith(("postgresql+asyncpg://", "postgresql://", "postgres://")):
        return PostgresPartitionedStateStoreBackend(db_url, workspace_id=workspace_id)
    return SQLiteStateStoreBackend(db_url, workspace_id=workspace_id)
