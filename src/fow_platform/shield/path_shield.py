"""Client path isolation shield (POP_T_154)."""

from __future__ import annotations

import fnmatch
from pathlib import Path

FORBIDDEN_PATTERNS: tuple[str, ...] = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "id_rsa*",
    "credentials.json",
    "secrets.yaml",
    "secrets.yml",
)


class PathShieldError(ValueError):
    """Raised when a path escapes the authorized root or targets forbidden secrets."""


class ClientPathShield:
    """Validates filesystem paths against traversal, symlink escapes, and secret filenames."""

    def __init__(self, base_dir: Path) -> None:
        self._base_dir = base_dir.resolve()

    @property
    def base_dir(self) -> Path:
        """Return resolved root boundary directory."""
        return self._base_dir

    def validate(self, candidate: str | Path) -> Path:
        """Resolve and validate candidate path within base_dir without touching secrets."""
        raw = str(candidate)
        if "\x00" in raw:
            raise PathShieldError("Null byte detected in path.")

        candidate_path = Path(raw)
        if candidate_path.is_absolute():
            resolved = candidate_path.resolve()
        else:
            resolved = (self._base_dir / candidate_path).resolve()

        try:
            resolved.relative_to(self._base_dir)
        except ValueError as exc:
            raise PathShieldError(
                f"Path '{candidate}' escapes authorized root '{self._base_dir}'."
            ) from exc

        for part in resolved.relative_to(self._base_dir).parts:
            if any(fnmatch.fnmatch(part.lower(), pat) for pat in FORBIDDEN_PATTERNS):
                raise PathShieldError(f"Access to protected secret file '{part}' is forbidden.")

        return resolved
