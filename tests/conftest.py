"""Tests use their own databases and a fake model. They never spend money or send traces."""

import os

# Set before any project import. load_dotenv does not replace a variable that already exists.
os.environ["ANTHROPIC_API_KEY"] = ""
os.environ["LANGSMITH_API_KEY"] = ""
os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGSMITH_TRACING_V2"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

import psycopg  # noqa: E402
import pytest  # noqa: E402
from psycopg.conninfo import make_conninfo  # noqa: E402

from repair_agent import config  # noqa: E402
from repair_agent.app import open_app  # noqa: E402
from repair_agent.channel import ScriptedChannel  # noqa: E402
from repair_agent.seed import load_conversations  # noqa: E402
from tests.fakes import FakeFaq, FakeModel  # noqa: E402

TEST_DB = "repair_test"


@pytest.fixture(scope="session")
def _app():
    with psycopg.connect(config.POSTGRES_URL, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {TEST_DB}")
    url = make_conninfo(config.POSTGRES_URL, dbname=TEST_DB)
    app = open_app(FakeModel(), FakeFaq(), postgres_url=url, mongo_db=TEST_DB)
    app.postgres_url = url
    yield app
    app.pool.close()


@pytest.fixture
def app(_app):
    """The app with fresh mock data and a working fake model."""
    _app.model = FakeModel()
    _app.visit_date = _app.reset()
    return _app


@pytest.fixture
def scripts():
    return {script["id"]: script for script in load_conversations()}


@pytest.fixture
def quiet():
    """Makes a scripted channel that prints nothing."""
    return lambda replies, answers=True: ScriptedChannel(replies, answers, show=lambda line: None)


@pytest.fixture
def day_channels(scripts, quiet):
    """Gives each customer of the full day their scripted replies."""
    by_visit = {script["visit_id"]: script for script in scripts.values() if script["in_day"]}
    return lambda call: quiet(by_visit[call["visit_id"]]["replies"], by_visit[call["visit_id"]].get("answers", True))


@pytest.fixture
def one(app):
    """Run a query and return its single row."""

    def query(sql, *params):
        with app.pool.connection() as conn:
            return conn.execute(sql, params).fetchone()

    return query
