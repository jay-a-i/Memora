"""Alembic revision metadata checks that do not need a database."""

from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"


def _scripts() -> ScriptDirectory:
    config = Config(str(ALEMBIC_INI))
    return ScriptDirectory.from_config(config)


def test_every_revision_id_fits_the_alembic_version_column():
    """alembic_version.version_num is VARCHAR(32); longer ids cannot be stored."""
    revisions = list(_scripts().walk_revisions())

    assert revisions
    assert [revision.revision for revision in revisions if len(revision.revision) > 32] == []


def test_there_is_exactly_one_head():
    """A merge or a forgotten down_revision must fail here, not at deploy time."""
    assert len(_scripts().get_heads()) == 1
