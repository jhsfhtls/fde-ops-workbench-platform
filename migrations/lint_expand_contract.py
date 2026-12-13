"""Alembic Expand-Migrate-Contract zero-downtime migration linter (ADR-002)."""

from __future__ import annotations

import ast
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

APPROVAL_MARKER = "# expand-contract: approved-contract-phase"

SQL_FORBIDDEN_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"\bDROP\s+TABLE\b", re.IGNORECASE),
        "Destructive DROP TABLE without contract approval.",
    ),
    (
        re.compile(r"\bDROP\s+COLUMN\b", re.IGNORECASE),
        "Destructive DROP COLUMN without contract approval.",
    ),
    (
        re.compile(r"\bALTER\s+TABLE\b[\s\S]*?\bALTER\s+COLUMN\b[\s\S]*?\bTYPE\b", re.IGNORECASE),
        "Blocking ALTER COLUMN TYPE without expand-migrate transition.",
    ),
    (
        re.compile(r"\bALTER\s+TABLE\b[\s\S]*?\bSET\s+NOT\s+NULL\b", re.IGNORECASE),
        "Blocking SET NOT NULL without expand-migrate transition.",
    ),
    (
        re.compile(r"\bRENAME\s+(?:COLUMN|TABLE|TO)\b", re.IGNORECASE),
        "Breaking RENAME operation without expand-migrate transition.",
    ),
    (
        re.compile(r"\bADD\s+COLUMN\b(?![\s\S]*?\bDEFAULT\b)[\s\S]*?\bNOT\s+NULL\b", re.IGNORECASE),
        "ADD COLUMN NOT NULL without DEFAULT locks/fails during rolling deploy.",
    ),
)


@dataclass(frozen=True)
class LintViolation:
    """Represents a single Expand-Migrate-Contract violation."""

    filename: str
    line: int
    message: str


def _kw_bool(call: ast.Call, name: str) -> bool | None:
    for kw in call.keywords:
        if (
            kw.arg == name
            and isinstance(kw.value, ast.Constant)
            and isinstance(kw.value.value, bool)
        ):
            return kw.value.value
    return None


def _has_kw(call: ast.Call, name: str) -> bool:
    return any(
        kw.arg == name and not (isinstance(kw.value, ast.Constant) and kw.value.value is None)
        for kw in call.keywords
    )


def _str_arg(call: ast.Call, index: int, kw_name: str | None = None) -> str | None:
    if len(call.args) > index:
        arg = call.args[index]
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            return arg.value
    if kw_name:
        for kw in call.keywords:
            if (
                kw.arg == kw_name
                and isinstance(kw.value, ast.Constant)
                and isinstance(kw.value.value, str)
            ):
                return kw.value.value
    return None


def _is_approved(lines: list[str], lineno: int) -> bool:
    if 1 <= lineno <= len(lines) and APPROVAL_MARKER in lines[lineno - 1]:
        return True
    return lineno >= 2 and APPROVAL_MARKER in lines[lineno - 2]


def _lint_op_call(
    call: ast.Call,
    attr: str,
    created_tables: set[str],
    lines: list[str],
    filename: str,
) -> list[LintViolation]:
    lineno = call.lineno
    if _is_approved(lines, lineno):
        return []

    violations: list[LintViolation] = []
    if attr in {"drop_table", "drop_column"}:
        violations.append(
            LintViolation(filename, lineno, f"Destructive op.{attr} blocked in upgrade().")
        )
    elif attr == "alter_column":
        if (
            _has_kw(call, "type_")
            or _kw_bool(call, "nullable") is False
            or _has_kw(call, "new_column_name")
        ):
            violations.append(
                LintViolation(
                    filename,
                    lineno,
                    "Blocking op.alter_column (type/nullable/rename) in upgrade().",
                )
            )
    elif attr == "rename_table":
        violations.append(
            LintViolation(filename, lineno, "Breaking op.rename_table blocked in upgrade().")
        )
    elif (
        attr == "add_column"
        and len(call.args) >= 2
        and isinstance(call.args[1], ast.Call)
        and _kw_bool(call.args[1], "nullable") is False
        and not _has_kw(call.args[1], "server_default")
    ):
        violations.append(
            LintViolation(
                filename,
                lineno,
                "op.add_column with nullable=False requires server_default.",
            )
        )
    elif attr == "create_index":
        table_name = _str_arg(call, 1, "table_name")
        if (
            table_name not in created_tables
            and _kw_bool(call, "postgresql_concurrently") is not True
        ):
            violations.append(
                LintViolation(
                    filename,
                    lineno,
                    "op.create_index on existing table requires postgresql_concurrently=True.",
                )
            )
    elif attr == "execute":
        sql_text = _str_arg(call, 0, "sqltext")
        if sql_text:
            for pattern, msg in SQL_FORBIDDEN_PATTERNS:
                if pattern.search(sql_text):
                    violations.append(LintViolation(filename, lineno, msg))
    return violations


def lint_migration_source(source: str, filename: str = "<memory>") -> list[LintViolation]:
    """Lint an Alembic migration file's upgrade() function for zero-downtime compliance."""
    tree = ast.parse(source, filename=filename)
    lines = source.splitlines()
    upgrade_fn = next(
        (
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "upgrade"
        ),
        None,
    )
    if upgrade_fn is None:
        return []

    created_tables: set[str] = set()
    violations: list[LintViolation] = []
    for node in ast.walk(upgrade_fn):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (
            isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and func.value.id == "op"
        ):
            continue
        if func.attr == "create_table":
            tname = _str_arg(node, 0, "table_name")
            if tname:
                created_tables.add(tname)
            continue
        violations.extend(_lint_op_call(node, func.attr, created_tables, lines, filename))

    return sorted(violations, key=lambda v: v.line)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint validating all migration scripts under given paths."""
    args = list(argv if argv is not None else sys.argv[1:])
    targets = [Path(arg) for arg in args] if args else [Path("migrations/versions")]

    files: list[Path] = []
    for target in targets:
        if target.is_dir():
            files.extend(sorted(target.glob("*.py")))
        elif target.is_file():
            files.append(target)

    all_violations: list[LintViolation] = []
    for path in files:
        all_violations.extend(lint_migration_source(path.read_text(encoding="utf-8"), str(path)))

    for violation in all_violations:
        print(f"{violation.filename}:{violation.line}: {violation.message}")

    if all_violations:
        return 1
    print(f"Expand-Migrate-Contract check passed ({len(files)} migration file(s)).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
