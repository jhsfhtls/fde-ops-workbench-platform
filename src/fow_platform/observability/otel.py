"""OpenTelemetry W3C TraceContext, log correlation, and low-cardinality guard (POP_T_048)."""

from __future__ import annotations

import json
import re
import secrets
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

TRACEPARENT_RE = re.compile(r"^00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$")

FORBIDDEN_METRIC_LABELS: frozenset[str] = frozenset(
    {"user_id", "tenant_id", "case_id", "request_id", "sub", "action_id", "idempotency_key"}
)
ALLOWED_METRIC_LABELS: frozenset[str] = frozenset(
    {"action_type", "status_class", "role", "service", "outcome"}
)


class CardinalityViolationError(ValueError):
    """Raised when an unbounded/forbidden label is attached to a Prometheus metric."""


@dataclass(frozen=True)
class TraceContext:
    """W3C TraceContext representation (`traceparent` header)."""

    trace_id: str
    span_id: str
    flags: str = "01"

    @classmethod
    def parse_or_create(cls, traceparent: str | None) -> TraceContext:
        """Parse a valid W3C traceparent header or generate a new root trace."""
        if traceparent:
            match = TRACEPARENT_RE.match(traceparent.strip().lower())
            if match:
                return cls(trace_id=match.group(1), span_id=match.group(2), flags=match.group(3))
        return cls(trace_id=secrets.token_hex(16), span_id=secrets.token_hex(8), flags="01")

    def to_header(self) -> str:
        """Render W3C traceparent header string."""
        return f"00-{self.trace_id}-{self.span_id}-{self.flags}"

    def child_span(self) -> TraceContext:
        """Derive a downstream child span preserving trace_id."""
        return TraceContext(trace_id=self.trace_id, span_id=secrets.token_hex(8), flags=self.flags)


class LowCardinalityMetricsRegistry:
    """In-process Prometheus counter registry enforcing POP_T_048 label cardinality."""

    def __init__(self) -> None:
        self._counters: dict[str, dict[tuple[tuple[str, str], ...], float]] = defaultdict(
            lambda: defaultdict(float)
        )

    def inc(self, name: str, labels: Mapping[str, str], value: float = 1.0) -> None:
        """Increment a metric counter after verifying all labels are bounded."""
        for key in labels:
            if key in FORBIDDEN_METRIC_LABELS:
                raise CardinalityViolationError(
                    f"High-cardinality label '{key}' is forbidden on Prometheus metrics."
                )
            if key not in ALLOWED_METRIC_LABELS:
                raise CardinalityViolationError(
                    f"Unapproved metric label '{key}'; allowed: {sorted(ALLOWED_METRIC_LABELS)}."
                )
        label_key = tuple(sorted((k, str(v)) for k, v in labels.items()))
        self._counters[name][label_key] += value

    def render_prometheus(self) -> str:
        """Render registered counters in Prometheus text exposition format."""
        lines: list[str] = []
        for metric_name in sorted(self._counters):
            lines.append(f"# TYPE {metric_name} counter")
            for label_pairs, val in sorted(self._counters[metric_name].items()):
                joined = ",".join(f'{k}="{v}"' for k, v in label_pairs)
                suffix = f"{{{joined}}}" if joined else ""
                lines.append(f"{metric_name}{suffix} {val}")
        return "\n".join(lines) + ("\n" if lines else "")


def format_correlated_log(
    level: str,
    service: str,
    message: str,
    trace: TraceContext,
    *,
    tenant_id: str | None = None,
    extra: Mapping[str, Any] | None = None,
) -> str:
    """Format a structured JSON log correlated with W3C trace_id and span_id."""
    record: dict[str, Any] = {
        "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "level": level.upper(),
        "service.name": service,
        "trace_id": trace.trace_id,
        "span_id": trace.span_id,
        "message": message,
    }
    if tenant_id is not None:
        record["tenant_id"] = tenant_id
    if extra:
        record.update(extra)
    return json.dumps(record, separators=(",", ":"))
