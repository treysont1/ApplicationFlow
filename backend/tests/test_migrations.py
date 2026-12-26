from pathlib import Path

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, inspect, text


def test_sync_progress_lease_migration_supports_sqlite(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_url = f"sqlite:///{tmp_path / 'migration.sqlite'}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    engine = create_engine(database_url)
    insert_run = text(
        """
        INSERT INTO sync_runs (
            oauth_account_id,
            requested_start_at,
            requested_end_at,
            status,
            error_categories
        )
        VALUES (
            :account_id,
            '2026-12-23 00:00:00',
            '2026-12-24 00:00:00',
            'running',
            '[]'
        )
        """
    )
    try:
        command.upgrade(config, "20261222_01")
        with engine.begin() as connection:
            connection.execute(insert_run, {"account_id": "account-1"})

        command.upgrade(config, "head")
        with engine.connect() as connection:
            run = connection.execute(
                text(
                    """
                    SELECT started_at, last_progress_at, run_generation
                    FROM sync_runs
                    WHERE oauth_account_id = 'account-1'
                    """
                )
            ).one()
        assert run.last_progress_at == run.started_at
        assert run.run_generation == 1
        columns = {
            column["name"]: column
            for column in inspect(engine).get_columns("sync_runs")
        }
        assert columns["last_progress_at"]["nullable"] is False

        with engine.begin() as connection:
            connection.execute(insert_run, {"account_id": "account-2"})
            new_run = connection.execute(
                text(
                    """
                    SELECT last_progress_at, run_generation
                    FROM sync_runs
                    WHERE oauth_account_id = 'account-2'
                    """
                )
            ).one()
        assert new_run.last_progress_at is not None
        assert new_run.run_generation == 1

        command.downgrade(config, "20261222_01")
        columns = {
            column["name"]
            for column in inspect(engine).get_columns("sync_runs")
        }
        assert "last_progress_at" not in columns
        assert "run_generation" not in columns
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT COUNT(*) FROM sync_runs")
            ).scalar_one() == 2
    finally:
        engine.dispose()
