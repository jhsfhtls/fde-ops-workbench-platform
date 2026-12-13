"""Tenant-scoped async session manager enforcing PostgreSQL SET LOCAL RLS context."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Protocol
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.engine.url import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from fow_platform.db.models import CaseSummary, OperationalCase


class InvalidTenantContextError(ValueError):
    """Raised when tenant_id is missing or not a valid UUID."""


class SuperuserConnectionError(RuntimeError):
    """Raised when application runtime attempts to connect as superuser 'postgres'."""


def validate_tenant_id(tenant_id: str | UUID) -> UUID:
    """Validate and normalize tenant_id into a strict UUID."""
    if isinstance(tenant_id, UUID):
        return tenant_id
    raw = str(tenant_id).strip()
    if not raw:
        raise InvalidTenantContextError("tenant_id must not be empty.")
    try:
        return UUID(raw)
    except ValueError as exc:
        raise InvalidTenantContextError(f"Invalid tenant_id UUID: '{tenant_id}'.") from exc


class DatabaseSessionManager:
    """Manages async PostgreSQL sessions with mandatory transactional RLS context."""

    def __init__(self, database_url: str, *, allow_superuser: bool = False) -> None:
        parsed = make_url(database_url)
        if not allow_superuser and parsed.username == "postgres":
            raise SuperuserConnectionError(
                "Runtime sessions must use non-superuser role 'fow_app_user', not 'postgres'."
            )
        self._engine = create_async_engine(database_url, pool_pre_ping=True)
        self._session_factory = async_sessionmaker(self._engine, expire_on_commit=False)

    @asynccontextmanager
    async def tenant_session(self, tenant_id: str | UUID) -> AsyncIterator[AsyncSession]:
        """Open a transaction pinned to app.current_tenant_id via SET LOCAL."""
        valid_tid = validate_tenant_id(tenant_id)
        async with self._session_factory() as session, session.begin():
            await session.execute(
                text("SELECT set_config('app.current_tenant_id', :tid, true)"),
                {"tid": str(valid_tid)},
            )
            yield session

    @asynccontextmanager
    async def raw_session(self) -> AsyncIterator[AsyncSession]:
        """Open a transaction without setting app.current_tenant_id (fail-closed checks)."""
        async with self._session_factory() as session, session.begin():
            yield session

    async def dispose(self) -> None:
        """Dispose connection pool resources."""
        await self._engine.dispose()


class CaseRepository(Protocol):
    """Repository interface for reading tenant operational cases."""

    async def list_cases(self, tenant_id: UUID) -> list[CaseSummary]:
        """List operational cases visible to the given tenant."""


class PostgresCaseRepository:
    """PostgreSQL case repository relying on physical FORCE RLS for tenant isolation."""

    def __init__(self, session_manager: DatabaseSessionManager) -> None:
        self._session_manager = session_manager

    async def list_cases(self, tenant_id: UUID) -> list[CaseSummary]:
        """Query operational_cases without a manual WHERE clause; RLS enforces isolation."""
        async with self._session_manager.tenant_session(tenant_id) as session:
            stmt = select(OperationalCase).order_by(OperationalCase.sla_due_at.asc())
            rows = (await session.scalars(stmt)).all()
            return [
                CaseSummary(
                    id=row.id,
                    tenant_id=row.tenant_id,
                    external_ref=row.external_ref,
                    case_type=row.case_type,
                    status=row.status,
                    financial_impact=row.financial_impact,
                    currency=row.currency,
                    sla_due_at=row.sla_due_at,
                    version=row.version,
                )
                for row in rows
            ]


class InMemoryCaseRepository:
    """Lightweight in-memory repository for fast offline domain/API unit tests."""

    def __init__(self, cases: Sequence[CaseSummary] = ()) -> None:
        self._cases = list(cases)

    async def list_cases(self, tenant_id: UUID) -> list[CaseSummary]:
        """Return cases scoped to tenant_id sorted by sla_due_at."""
        scoped = [case for case in self._cases if case.tenant_id == tenant_id]
        return sorted(scoped, key=lambda c: c.sla_due_at)
