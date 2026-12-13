"""Database models and tenant-scoped RLS session management."""

from fow_platform.db.audit import (
    GENESIS_HASH,
    AuditRecord,
    compute_event_hash,
    verify_audit_chain,
)
from fow_platform.db.models import (
    AuditEvent,
    Base,
    CaseSummary,
    OperationalCase,
    ProposedAction,
    WritebackOutbox,
)
from fow_platform.db.session import (
    CaseRepository,
    DatabaseSessionManager,
    InMemoryCaseRepository,
    InvalidTenantContextError,
    PostgresCaseRepository,
    SuperuserConnectionError,
    validate_tenant_id,
)

__all__ = [
    "GENESIS_HASH",
    "AuditEvent",
    "AuditRecord",
    "Base",
    "CaseRepository",
    "CaseSummary",
    "DatabaseSessionManager",
    "InMemoryCaseRepository",
    "InvalidTenantContextError",
    "OperationalCase",
    "PostgresCaseRepository",
    "ProposedAction",
    "SuperuserConnectionError",
    "WritebackOutbox",
    "compute_event_hash",
    "validate_tenant_id",
    "verify_audit_chain",
]
