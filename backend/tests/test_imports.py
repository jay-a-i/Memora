"""Import and application-entry-point smoke tests."""

from __future__ import annotations


def test_backend_packages_import_cleanly():
    import agent
    import api
    import core
    import db
    import schemas
    import services
    import tools

    assert agent.AgentContext
    assert api.router
    assert core.settings
    assert db.User
    assert schemas.ChatRequestSchema
    assert services.ProcessFile
    assert tools.TOOLS_MAP


def test_agent_lazy_exports_resolve():
    import agent

    assert callable(agent.get_graph)
    assert agent.checkpointer_manager is not None
    assert callable(agent.psycopg_dsn)


def test_server_app_registers_the_expected_routes():
    from server import app

    paths = set(app.openapi()["paths"])
    assert "/api/v1/chat/stream" in paths
    assert "/api/v1/auth/login" in paths
    assert "/api/v1/documents/upload" in paths
    assert "/health" in paths
