"""Unit tests for Alembic Expand-Migrate-Contract zero-downtime linter."""

from __future__ import annotations

from pathlib import Path

from migrations.lint_expand_contract import lint_migration_source, main


def test_blocks_destructive_alembic_operations() -> None:
    bad_migration = """
from alembic import op
import sqlalchemy as sa

def upgrade() -> None:
    op.drop_table("legacy_cases")
    op.drop_column("operational_cases", "old_col")
    op.alter_column("operational_cases", "status", nullable=False)
    op.add_column("operational_cases", sa.Column("extra", sa.Text(), nullable=False))
    op.create_index("idx_extra", "operational_cases", ["extra"])
    op.execute("ALTER TABLE operational_cases ALTER COLUMN status TYPE VARCHAR(32);")
"""
    violations = lint_migration_source(bad_migration, "bad.py")
    assert len(violations) == 6


def test_allows_expand_phase_and_approved_contract_marker() -> None:
    marker = "# expand-contract: approved-contract-phase"
    safe_migration = (
        "from alembic import op\n"
        "import sqlalchemy as sa\n\n"
        "def upgrade() -> None:\n"
        '    op.add_column("operational_cases", sa.Column("notes", sa.Text(), nullable=True))\n'
        '    op.create_index("idx_notes", "operational_cases", ["notes"], '
        "postgresql_concurrently=True)\n"
        f'    op.drop_column("operational_cases", "deprecated_col")  {marker}\n'
    )
    assert lint_migration_source(safe_migration, "safe.py") == []


def test_real_initial_migration_passes_linter() -> None:
    assert main(["migrations/versions"]) == 0
    assert Path("migrations/versions/0001_initial_rls_schema.py").is_file()
