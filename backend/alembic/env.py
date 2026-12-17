"""Alembic environment for the Memora schema.

The application URL is async (``postgresql+asyncpg``). Alembic runs
synchronously with psycopg, so this module replaces only the driver and keeps
the rest of the URL (credentials, host, port, database, query parameters)
constructed by SQLAlchemy rather than by string manipulation.
"""

from __future__ import annotations

import logging
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool
from sqlalchemy.engine import make_url

# Importing the models registers every table on Base.metadata. Import the
# package modules explicitly; the package __init__ already loads them, but
# being explicit keeps autogenerate honest if exports change.
from db.models.auth_token import AuthToken  # noqa: F401
from db.models.base import Base
from db.models.chat import ChatMessage, ChatSession  # noqa: F401
from db.models.credit import CreditAccount, CreditLedger  # noqa: F401
from db.models.document import Document, DocumentChunk  # noqa: F401
from db.models.payment import PaymentEvent, PaymentOrder  # noqa: F401
from db.models.user import User, UserSession  # noqa: F401

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

logger = logging.getLogger("alembic.env")
target_metadata = Base.metadata


def sync_database_url() -> str:
    """Return a psycopg URL, preferring an explicit ``sqlalchemy.url``.

    Tests and tooling can point Alembic at a disposable database without
    changing the application settings. When no URL is set, derive it from the
    one source of truth, ``settings.DATABASE_URL``.
    """
    configured = config.get_main_option("sqlalchemy.url")
    if configured:
        url = make_url(configured)
    else:
        from core.config import settings

        url = make_url(settings.DATABASE_URL)

    return url.set(drivername="postgresql+psycopg").render_as_string(hide_password=False)


def run_migrations_offline() -> None:
    context.configure(
        url=sync_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = create_engine(sync_database_url(), poolclass=pool.NullPool)

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )

        with context.begin_transaction():
            context.run_migrations()

    connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
