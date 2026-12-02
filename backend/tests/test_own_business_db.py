"""A business database of your own (decision 0045).

`BUSINESS_DB_PATH` may name any SQLite file. Without the demo company's tables,
Luna gets `sql_select` alone, its description lists the file's tables, the
prompt names your company, and the file stays read-only and is never reseeded.
"""

import datetime as dt
import sqlite3
from argparse import Namespace

import pytest

from app import cli
from app.agent.business_seed import seed_business_db
from app.agent.loop import DEMO_INTRO, OWN_HYBRID_WHEN, run_agent, system_prompt
from app.agent.registry import ToolContext
from app.agent.tools import build_registry
from app.agent.tools.business import SCHEMA_SUMMARY, business_schema, uses_own_database
from app.core.config import Settings
from app.llm.base import ChatTurn, ToolCall
from app.llm.fake_client import FakeLLMClient

TODAY = dt.date(2026, 12, 2)


def make_shop(path) -> None:
    cx = sqlite3.connect(path)
    cx.executescript(
        """
        CREATE TABLE "bike models" (id INTEGER PRIMARY KEY, name TEXT, kind TEXT, price REAL);
        CREATE TABLE rentals (id INTEGER PRIMARY KEY, model_id INTEGER, day TEXT,
            note TEXT);
        CREATE VIEW daily AS SELECT day, COUNT(*) AS n FROM rentals GROUP BY day;
        INSERT INTO "bike models" VALUES (1, 'Trail 1', 'mountain', 900),
            (2, 'City 2', 'city', 450), (3, 'Road 3', 'road', 1200);
        INSERT INTO rentals VALUES (1, 1, '2026-11-01', 'ok'), (2, 2, '2026-11-01', 'ok'),
            (3, 2, '2026-11-02', 'ok');
        """
    )
    cx.executemany(
        "INSERT INTO rentals (model_id, day, note) VALUES (1, '2026-11-03', ?)",
        [(f"note number {i}",) for i in range(20)],
    )
    cx.commit()
    cx.close()


@pytest.fixture
def shop(tmp_path):
    path = tmp_path / "shop.db"
    make_shop(path)
    return path


@pytest.fixture
def settings(shop, tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        business_db_path=shop,
        business_name="Acme Bikes",
        business_description="a bicycle rental shop",
    )


@pytest.fixture(scope="module")
def demo_db(tmp_path_factory):
    path = tmp_path_factory.mktemp("business") / "hilda_luna.db"
    seed_business_db(path)
    return path


def test_the_demo_database_is_recognized(demo_db):
    schema = business_schema(demo_db)
    assert schema.demo and schema.summary == SCHEMA_SUMMARY
    assert not uses_own_database(Settings(_env_file=None, business_db_path=demo_db))


def test_no_file_is_not_your_own_database(tmp_path):
    assert business_schema(tmp_path / "none.db") is None
    assert not uses_own_database(Settings(_env_file=None, business_db_path=tmp_path / "x.db"))


def test_your_own_database_gets_sql_select_alone(settings):
    assert uses_own_database(settings)
    registry = build_registry(settings=settings)
    assert registry.names == ["sql_select", "make_chart"]


def test_the_demo_database_keeps_every_tool(demo_db):
    names = build_registry(settings=Settings(_env_file=None, business_db_path=demo_db)).names
    assert names == build_registry().names
    assert {"check_inventory", "sales_report", "supplier_purchases", "fx_rate"} <= set(names)


def test_the_description_lists_your_tables_and_their_short_values(settings):
    [tool] = [build_registry(settings=settings).get("sql_select")]
    text = tool.description
    assert 'CREATE TABLE "bike models" (id INTEGER PRIMARY KEY, name TEXT' in text
    assert "CREATE TABLE rentals" in text and "CREATE VIEW daily" in text
    assert "-- bike models.kind: 'city', 'mountain', 'road'" in text
    assert "-- rentals.note" not in text  # more than a handful of values
    assert "productos" not in text


def test_a_large_schema_is_cut_with_the_rest_named(tmp_path, monkeypatch):
    path = tmp_path / "wide.db"
    cx = sqlite3.connect(path)
    for i in range(60):
        cx.execute(f"CREATE TABLE t{i:02} ({', '.join(f'col_{j} TEXT' for j in range(30))})")
    cx.commit()
    cx.close()
    summary = business_schema(path).summary
    assert len(summary) <= 8000
    assert "more, not described here" in summary and "t59" in summary


def test_the_schema_is_read_again_when_the_file_changes(shop):
    before = business_schema(shop).summary
    cx = sqlite3.connect(shop)
    cx.execute("CREATE TABLE stores (id INTEGER, city TEXT)")
    cx.commit()
    cx.close()
    assert "CREATE TABLE stores" not in before
    assert "CREATE TABLE stores" in business_schema(shop).summary


def test_sql_select_reads_your_tables_and_cannot_write(settings):
    registry = build_registry(settings=settings)
    ctx = ToolContext(settings)
    result = registry.execute(
        "sql_select", {"query": 'SELECT kind, price FROM "bike models" ORDER BY price'}, ctx
    )
    assert result.ok, result.error
    assert result.content["rows"] == [["city", 450], ["mountain", 900], ["road", 1200]]

    refused = registry.execute("sql_select", {"query": "DELETE FROM rentals"}, ctx)
    assert not refused.ok
    with sqlite3.connect(settings.business_db_file) as cx:
        assert cx.execute("SELECT COUNT(*) FROM rentals").fetchone()[0] == 23


def test_the_prompt_names_your_company_not_the_demo(settings):
    llm = FakeLLMClient(
        turns=[
            ChatTurn(
                content="",
                tool_calls=[ToolCall("sql_select", {"query": "SELECT COUNT(*) FROM rentals"})],
            ),
            ChatTurn(content="There are 23 rentals, from the database."),
        ]
    )
    trace = run_agent(
        "How many rentals are there?",
        llm=llm,
        registry=build_registry(settings=settings),
        ctx=ToolContext(settings),
        model="fake",
        today=TODAY,
    )
    assert trace.status == "answered" and trace.tools_used == ["sql_select"]
    prompt = llm.chat_calls[0]["messages"][0]["content"]
    assert prompt.startswith("You are Luna, the assistant of Acme Bikes, a bicycle rental shop.")
    assert "Hilda" not in prompt and "SKU" not in prompt


def test_the_own_database_prompt_with_documents_has_no_demo_subjects():
    prompt = system_prompt(TODAY, documents=True, own_intro="You are Luna, the assistant of X.")
    assert OWN_HYBRID_WHEN in prompt
    assert DEMO_INTRO not in prompt and "stock, sales" not in prompt
    assert DEMO_INTRO in system_prompt(TODAY, documents=True)


def test_seeding_never_replaces_your_own_database(shop, capsys):
    before = shop.read_bytes()
    assert cli.cmd_seed_business_db(Namespace(path=str(shop), force=False)) == 1
    assert "not the demo database" in capsys.readouterr().err
    assert shop.read_bytes() == before


def test_seeding_replaces_a_file_that_is_not_sqlite_only_with_force(tmp_path):
    path = tmp_path / "junk.db"
    path.write_bytes(b"not a database at all, just bytes" * 10)
    assert cli.cmd_seed_business_db(Namespace(path=str(path), force=False)) == 1
    assert cli.cmd_seed_business_db(Namespace(path=str(path), force=True)) == 0
    assert business_schema(path).demo


def test_seeding_the_demo_database_again_still_works(demo_db):
    assert cli.cmd_seed_business_db(Namespace(path=str(demo_db), force=False)) == 0


def test_an_empty_business_db_path_means_the_default(tmp_path, monkeypatch):
    monkeypatch.setenv("BUSINESS_DB_PATH", "")
    settings = Settings(_env_file=None, data_dir=tmp_path)
    assert settings.business_db_file == tmp_path / "business" / "hilda_luna.db"
