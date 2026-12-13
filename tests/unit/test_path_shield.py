"""Unit tests for ClientPathShield (POP_T_154)."""

from __future__ import annotations

from pathlib import Path

import pytest

from fow_platform.shield import ClientPathShield, PathShieldError


def test_allows_safe_relative_path(tmp_path: Path) -> None:
    shield = ClientPathShield(tmp_path)
    target = tmp_path / "catalog" / "action_types.yaml"
    target.parent.mkdir(parents=True)
    target.write_text("actions: []\n", encoding="utf-8")

    assert shield.validate("catalog/action_types.yaml") == target.resolve()


@pytest.mark.parametrize(
    "unsafe_path",
    [
        "../outside.txt",
        "../../etc/passwd",
        "/etc/passwd",
        "sub/../../secret.txt",
        ".env",
        "config/.env.local",
        "certs/server.pem",
        "certs/private.key",
        "keys/id_rsa",
        "credentials.json",
        "bad\x00path.txt",
    ],
)
def test_blocks_traversal_and_secret_paths(tmp_path: Path, unsafe_path: str) -> None:
    shield = ClientPathShield(tmp_path)
    with pytest.raises(PathShieldError):
        shield.validate(unsafe_path)
