"""Tamper-evident SHA-256 audit hash-chain primitives (ADR-004)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

GENESIS_HASH = "0" * 64


@dataclass(frozen=True)
class AuditRecord:
    """Immutable audit event linked into a per-tenant SHA-256 hash chain."""

    id: UUID
    tenant_id: UUID
    entity_type: str
    entity_id: UUID
    event_type: str
    actor_sub: str
    payload: dict[str, Any]
    prev_hash: str
    event_hash: str
    created_at: datetime


def compute_event_hash(
    *,
    prev_hash: str,
    tenant_id: UUID,
    entity_type: str,
    entity_id: UUID,
    event_type: str,
    actor_sub: str,
    payload: dict[str, Any],
    created_at: datetime,
) -> str:
    """Compute deterministic SHA-256 digest over canonical JSON event fields."""
    canonical = json.dumps(
        {
            "prev_hash": prev_hash,
            "tenant_id": str(tenant_id),
            "entity_type": entity_type,
            "entity_id": str(entity_id),
            "event_type": event_type,
            "actor_sub": actor_sub,
            "payload": payload,
            "created_at": created_at.astimezone(UTC).isoformat(),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def verify_audit_chain(records: Sequence[AuditRecord]) -> tuple[bool, str]:
    """Verify hash-chain continuity and SHA-256 integrity across ordered records."""
    expected_prev = GENESIS_HASH
    for idx, rec in enumerate(records):
        if rec.prev_hash != expected_prev:
            return False, f"Broken prev_hash link at index {idx} (event {rec.id})."
        recomputed = compute_event_hash(
            prev_hash=rec.prev_hash,
            tenant_id=rec.tenant_id,
            entity_type=rec.entity_type,
            entity_id=rec.entity_id,
            event_type=rec.event_type,
            actor_sub=rec.actor_sub,
            payload=rec.payload,
            created_at=rec.created_at,
        )
        if rec.event_hash != recomputed:
            return False, f"Hash mismatch at index {idx} (event {rec.id})."
        expected_prev = rec.event_hash
    return True, "OK"
