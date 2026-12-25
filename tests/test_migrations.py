from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_alembic_scaffold_files_exist():
    assert (REPO_ROOT / "alembic.ini").exists()
    assert (REPO_ROOT / "migrations" / "env.py").exists()
    assert (REPO_ROOT / "migrations" / "script.py.mako").exists()


def test_initial_migration_defines_core_tables():
    initial_migration = REPO_ROOT / "migrations" / "versions" / "0001_initial_schema.py"
    assert initial_migration.exists()

    initial_text = initial_migration.read_text(encoding="utf-8")
    assert "workflow_runs" in initial_text
    assert "step_durations" in initial_text
    assert "test_durations" in initial_text
    assert "test_outcomes" in initial_text


def test_migrated_schema_matches_sqlite_bootstrap_schema(tmp_path, monkeypatch):
    """Alembic and Storage._init_schema both define the schema; they must not drift."""
    import sqlite3

    from alembic import command
    from alembic.config import Config

    from ci_hunter.storage import Storage

    migrated = tmp_path / "migrated.db"
    monkeypatch.setenv("CI_HUNTER_ALEMBIC_URL", f"sqlite:///{migrated}")
    config = Config(str(REPO_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    command.upgrade(config, "head")

    bootstrapped = tmp_path / "bootstrapped.db"
    Storage(str(bootstrapped)).close()

    def describe(path):
        connection = sqlite3.connect(path)
        try:
            schema = {}
            tables = [
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' "
                    "AND name NOT LIKE 'sqlite_%' AND name != 'alembic_version'"
                )
            ]
            for table in tables:
                columns = {
                    row[1]: (row[3], row[5])
                    for row in connection.execute(f"PRAGMA table_info({table})")
                }
                indexes = {
                    row[1]
                    for row in connection.execute(f"PRAGMA index_list({table})")
                    if not row[1].startswith("sqlite_autoindex")
                }
                schema[table] = (columns, indexes)
            return schema
        finally:
            connection.close()

    assert describe(migrated) == describe(bootstrapped)
