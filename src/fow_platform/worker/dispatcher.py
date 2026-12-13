"""Redis queue worker with lease locks, exponential backoff, DLQ, and idempotent ERP writeback."""

from __future__ import annotations

import asyncio
import json
from collections import deque
from dataclasses import asdict, dataclass, replace
from typing import Any, Protocol

import httpx
import redis.asyncio as redis_async


class ErpDispatchError(RuntimeError):
    """Raised when downstream ERP/CRM fails to process a writeback."""


@dataclass(frozen=True)
class ErpDispatchResult:
    """Result returned by downstream ERP endpoint."""

    status_code: int
    applied: bool
    external_tx_id: str


@dataclass(frozen=True)
class OutboxJob:
    """Serializable writeback job placed onto the worker queue."""

    outbox_id: str
    tenant_id: str
    action_id: str
    idempotency_key: str
    target_system: str
    payload: dict[str, Any]
    attempts: int = 0
    traceparent: str | None = None

    def to_json(self) -> str:
        return json.dumps(asdict(self), separators=(",", ":"))

    @classmethod
    def from_json(cls, raw: str) -> OutboxJob:
        return cls(**json.loads(raw))


class ErpClient(Protocol):
    """Downstream ERP/CRM writeback contract supporting Idempotency-Key."""

    async def writeback(self, job: OutboxJob) -> ErpDispatchResult: ...


class InMemoryMockErp:
    """Thread/async-safe idempotent ERP simulator for unit and adversarial tests."""

    def __init__(self, *, fail_times: int = 0) -> None:
        self._lock = asyncio.Lock()
        self._fail_remaining = fail_times
        self.seen_keys: dict[str, str] = {}
        self.effects_count = 0
        self.calls_count = 0

    async def writeback(self, job: OutboxJob) -> ErpDispatchResult:
        async with self._lock:
            self.calls_count += 1
            if self._fail_remaining > 0:
                self._fail_remaining -= 1
                raise ErpDispatchError("Simulated transient ERP 503 failure.")
            existing_tx = self.seen_keys.get(job.idempotency_key)
            if existing_tx is not None:
                return ErpDispatchResult(status_code=200, applied=False, external_tx_id=existing_tx)
            tx_id = f"erp-tx-{len(self.seen_keys) + 1}"
            self.seen_keys[job.idempotency_key] = tx_id
            self.effects_count += 1
            return ErpDispatchResult(status_code=201, applied=True, external_tx_id=tx_id)


class HttpErpClient:
    """Async HTTP client dispatching idempotent writebacks with traceparent propagation."""

    def __init__(self, base_url: str, timeout_seconds: float = 5.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds

    async def writeback(self, job: OutboxJob) -> ErpDispatchResult:
        headers = {"Idempotency-Key": job.idempotency_key}
        if job.traceparent:
            headers["traceparent"] = job.traceparent
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(
                    f"{self._base_url}/api/writebacks",
                    json={"action_id": job.action_id, "payload": job.payload},
                    headers=headers,
                )
                resp.raise_for_status()
                body = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ErpDispatchError(f"HTTP writeback failed: {exc}") from exc
        return ErpDispatchResult(
            status_code=resp.status_code,
            applied=bool(body.get("applied", True)),
            external_tx_id=str(body.get("external_tx_id", "")),
        )


class QueueBackend(Protocol):
    """Queue + distributed lease + DLQ contract."""

    async def enqueue(self, item_json: str) -> None: ...
    async def dequeue(self) -> str | None: ...
    async def acquire_lease(
        self, outbox_id: str, worker_id: str, ttl_seconds: int = 30
    ) -> bool: ...
    async def release_lease(self, outbox_id: str) -> None: ...
    async def push_dlq(self, item_json: str) -> None: ...
    async def replay_dlq(self) -> int: ...
    async def queue_length(self) -> int: ...
    async def dlq_length(self) -> int: ...


class InMemoryQueueBackend:
    """In-memory queue backend for fast deterministic unit testing."""

    def __init__(self) -> None:
        self._queue: deque[str] = deque()
        self._dlq: deque[str] = deque()
        self._leases: dict[str, str] = {}

    async def enqueue(self, item_json: str) -> None:
        self._queue.append(item_json)

    async def dequeue(self) -> str | None:
        return self._queue.popleft() if self._queue else None

    async def acquire_lease(self, outbox_id: str, worker_id: str, ttl_seconds: int = 30) -> bool:
        if outbox_id in self._leases:
            return False
        self._leases[outbox_id] = worker_id
        return True

    async def release_lease(self, outbox_id: str) -> None:
        self._leases.pop(outbox_id, None)

    async def push_dlq(self, item_json: str) -> None:
        self._dlq.append(item_json)

    async def replay_dlq(self) -> int:
        count = len(self._dlq)
        while self._dlq:
            self._queue.append(self._dlq.popleft())
        return count

    async def queue_length(self) -> int:
        return len(self._queue)

    async def dlq_length(self) -> int:
        return len(self._dlq)


class RedisQueueBackend:
    """Redis-backed queue with atomic SET NX EX lease locks and DLQ replay."""

    def __init__(self, redis_url: str, namespace: str = "fow:outbox") -> None:
        self._client = redis_async.from_url(redis_url, decode_responses=True)
        self._queue_key = f"{namespace}:queue"
        self._dlq_key = f"{namespace}:dlq"
        self._lease_prefix = f"{namespace}:lease"

    async def enqueue(self, item_json: str) -> None:
        await self._client.rpush(self._queue_key, item_json)

    async def dequeue(self) -> str | None:
        val = await self._client.lpop(self._queue_key)
        return str(val) if val is not None else None

    async def acquire_lease(self, outbox_id: str, worker_id: str, ttl_seconds: int = 30) -> bool:
        ok = await self._client.set(
            f"{self._lease_prefix}:{outbox_id}", worker_id, nx=True, ex=ttl_seconds
        )
        return bool(ok)

    async def release_lease(self, outbox_id: str) -> None:
        await self._client.delete(f"{self._lease_prefix}:{outbox_id}")

    async def push_dlq(self, item_json: str) -> None:
        await self._client.rpush(self._dlq_key, item_json)

    async def replay_dlq(self) -> int:
        moved = 0
        while True:
            item = await self._client.lpop(self._dlq_key)
            if item is None:
                break
            await self._client.rpush(self._queue_key, str(item))
            moved += 1
        return moved

    async def queue_length(self) -> int:
        return int(await self._client.llen(self._queue_key))

    async def dlq_length(self) -> int:
        return int(await self._client.llen(self._dlq_key))

    async def close(self) -> None:
        await self._client.aclose()


class WritebackWorker:
    """Consumes outbox jobs, enforces lease locks, retries with backoff, and routes to DLQ."""

    def __init__(
        self,
        queue: QueueBackend,
        erp_client: ErpClient,
        *,
        max_attempts: int = 3,
        base_backoff_seconds: float = 0.01,
    ) -> None:
        self._queue, self._erp = queue, erp_client
        self._max_attempts, self._base_backoff = max_attempts, base_backoff_seconds

    async def process_one(self, worker_id: str) -> str | None:
        """Process at most one queued job. Returns status ('dispatched'|'requeued'|'dlq'|None)."""
        raw = await self._queue.dequeue()
        if raw is None:
            return None
        job = OutboxJob.from_json(raw)
        if not await self._queue.acquire_lease(job.outbox_id, worker_id):
            await self._queue.enqueue(raw)
            return "skipped_locked"

        try:
            await self._erp.writeback(job)
            return "dispatched"
        except ErpDispatchError:
            next_attempts = job.attempts + 1
            if next_attempts >= self._max_attempts:
                await self._queue.push_dlq(replace(job, attempts=next_attempts).to_json())
                return "dlq"
            await asyncio.sleep(self._base_backoff * (2 ** (next_attempts - 1)))
            await self._queue.enqueue(replace(job, attempts=next_attempts).to_json())
            return "requeued"
        finally:
            await self._queue.release_lease(job.outbox_id)
