import dataclasses
import os

import httpx
import pytest
import respx

from app import config, database
from app.main import app

KEY = "test-key-1"
OTHER_KEY = "test-key-2"


@pytest.fixture
def settings_factory(tmp_path, monkeypatch):
    def make(**overrides):
        base = dict(
            on_vercel=False,
            api_keys=[KEY, OTHER_KEY],
            auth_disabled=False,
            # Set TEST_DATABASE_URL to run the suite against Postgres.
            database_url=os.getenv("TEST_DATABASE_URL") or f"sqlite+aiosqlite:///{tmp_path}/test.db",
            magic_hour_api_key="mh",
            replicate_token="rep",
            fal_key="fal",
            blob_token="",
            poll_min_interval_seconds=0.0,
        )
        base.update(overrides)
        new = dataclasses.replace(config.Settings(), **base)
        monkeypatch.setattr(config, "settings", new)
        return new

    return make


@pytest.fixture
async def client(settings_factory):
    settings_factory()
    await database.reset_for_tests()
    await database.init_db()
    async with database.get_engine().begin() as conn:
        await conn.run_sync(database.Base.metadata.drop_all)
        await conn.run_sync(database.Base.metadata.create_all)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    await database.reset_for_tests()


@pytest.fixture
def auth():
    return {"Authorization": f"Bearer {KEY}"}


@pytest.fixture
def other_auth():
    return {"X-API-Key": OTHER_KEY}


@pytest.fixture
def mock_api():
    # Only provider hosts are mocked; the ASGI test client does not go through respx.
    with respx.mock(assert_all_called=False) as router:
        yield router
