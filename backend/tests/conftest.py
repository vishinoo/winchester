import asyncio

import pytest

from winchester import config, db, engine, providers, secrets, settings


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("WINCHESTER_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    secrets.use_memory_store()
    providers.script_mock(None)
    engine.engine.__init__()
    db.init_db(config.db_path())
    use_mock()
    yield tmp_path
    providers.script_mock(None)
    db.dispose()


def use_mock(**over):
    mock = {"provider": "mock"}
    s = settings.Settings(roles={"planner": mock, "worker": mock, "reviewer": mock}, timezone="America/New_York", **over)
    return settings.save(s)


def go(coro):
    """Run a coroutine, then shut the engine down cleanly, as a real restart would."""
    async def main():
        engine.engine.__init__()
        try:
            return await asyncio.wait_for(coro, 30)
        finally:
            await engine.engine.shutdown()
    return asyncio.run(main())
