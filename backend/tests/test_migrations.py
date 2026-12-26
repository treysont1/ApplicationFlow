from pathlib import Path
import uuid

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from app.database import create_database_engine


def test_application_migrations_support_sqlite_upgrade_and_downgrade(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_url = f"sqlite:///{tmp_path / 'migration.sqlite'}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    engine = create_database_engine(database_url)
    user_id = uuid.uuid4().hex
    account_id = uuid.uuid4().hex
    email_id = uuid.uuid4().hex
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
            connection.execute(
                text(
                    """
                    INSERT INTO users (id, google_subject, verified_email)
                    VALUES (:id, 'migration-user', 'person@example.com')
                    """
                ),
                {"id": user_id},
            )
            connection.execute(
                text(
                    """
                    INSERT INTO oauth_accounts (
                        id, user_id, gmail_email, granted_scopes,
                        encrypted_access_token
                    )
                    VALUES (
                        :id, :user_id, 'mailbox@example.com', '[]', :token
                    )
                    """
                ),
                {"id": account_id, "user_id": user_id, "token": b"encrypted-token"},
            )
            connection.execute(
                text(
                    """
                    INSERT INTO emails (
                        id, oauth_account_id, gmail_message_id, received_at
                    )
                    VALUES (
                        :id, :account_id, 'gmail-message',
                        '2026-12-23 00:00:00'
                    )
                    """
                ),
                {"id": email_id, "account_id": account_id},
            )
            connection.execute(insert_run, {"account_id": account_id})

        command.upgrade(config, "head")
        assert {
            "companies",
            "applications",
            "application_email_links",
            "application_events",
        } <= set(inspect(engine).get_table_names())
        with engine.connect() as connection:
            run = connection.execute(
                text(
                    """
                    SELECT started_at, last_progress_at, run_generation
                    FROM sync_runs
                    WHERE oauth_account_id = :account_id
                    """
                ),
                {"account_id": account_id},
            ).one()
        assert run.last_progress_at == run.started_at
        assert run.run_generation == 1
        columns = {
            column["name"]: column
            for column in inspect(engine).get_columns("sync_runs")
        }
        assert columns["last_progress_at"]["nullable"] is False
        assert {
            column["name"]: column
            for column in inspect(engine).get_columns("emails")
        }["user_id"]["nullable"] is False
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT user_id FROM emails WHERE id = :id"),
                {"id": email_id},
            ).scalar_one() == user_id
        email_link_foreign_keys = inspect(engine).get_foreign_keys(
            "application_email_links"
        )
        assert any(
            foreign_key["constrained_columns"] == ["email_id", "user_id"]
            and foreign_key["referred_columns"] == ["id", "user_id"]
            for foreign_key in email_link_foreign_keys
        )
        event_constraints = inspect(engine).get_unique_constraints(
            "application_events"
        )
        assert any(
            constraint["column_names"] == ["id", "application_id", "user_id"]
            for constraint in event_constraints
        )
        event_foreign_keys = inspect(engine).get_foreign_keys(
            "application_events"
        )
        assert any(
            foreign_key["constrained_columns"]
            == ["supersedes_event_id", "application_id", "user_id"]
            and foreign_key["referred_columns"]
            == ["id", "application_id", "user_id"]
            for foreign_key in event_foreign_keys
        )

        company_id = uuid.uuid4().hex
        original_application_id = uuid.uuid4().hex
        other_application_id = uuid.uuid4().hex
        original_event_id = uuid.uuid4().hex
        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO companies (id, user_id, name, normalized_name)
                    VALUES (:id, :user_id, 'Example Corp', 'example corp')
                    """
                ),
                {"id": company_id, "user_id": user_id},
            )
            for application_id in (
                original_application_id,
                other_application_id,
            ):
                connection.execute(
                    text(
                        """
                        INSERT INTO applications (id, user_id, company_id)
                        VALUES (:id, :user_id, :company_id)
                        """
                    ),
                    {
                        "id": application_id,
                        "user_id": user_id,
                        "company_id": company_id,
                    },
                )
            connection.execute(
                text(
                    """
                    INSERT INTO application_events (
                        id, application_id, user_id, email_id, event_type,
                        occurred_at
                    )
                    VALUES (
                        :id, :application_id, :user_id, :email_id,
                        'application_received', '2026-12-23 00:00:00'
                    )
                    """
                ),
                {
                    "id": original_event_id,
                    "application_id": original_application_id,
                    "user_id": user_id,
                    "email_id": email_id,
                },
            )
        with pytest.raises(IntegrityError):
            with engine.begin() as connection:
                connection.execute(
                    text(
                        """
                        INSERT INTO application_events (
                            id, application_id, user_id, email_id, event_action,
                            origin, supersedes_event_id
                        )
                        VALUES (
                            :id, :application_id, :user_id, :email_id,
                            'retract', 'manual', :supersedes_event_id
                        )
                        """
                    ),
                    {
                        "id": uuid.uuid4().hex,
                        "application_id": other_application_id,
                        "user_id": user_id,
                        "email_id": email_id,
                        "supersedes_event_id": original_event_id,
                    },
                )
        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO application_events (
                        id, application_id, user_id, email_id, event_action,
                        origin, supersedes_event_id
                    )
                    VALUES (
                        :id, :application_id, :user_id, :email_id,
                        'retract', 'manual', :supersedes_event_id
                    )
                    """
                ),
                {
                    "id": uuid.uuid4().hex,
                    "application_id": original_application_id,
                    "user_id": user_id,
                    "email_id": email_id,
                    "supersedes_event_id": original_event_id,
                },
            )

        with engine.begin() as connection:
            second_user_id = uuid.uuid4().hex
            second_account_id = uuid.uuid4().hex
            connection.execute(
                text(
                    """
                    INSERT INTO users (id, google_subject, verified_email)
                    VALUES (:id, 'second-migration-user', 'second@example.com')
                    """
                ),
                {"id": second_user_id},
            )
            connection.execute(
                text(
                    """
                    INSERT INTO oauth_accounts (
                        id, user_id, gmail_email, granted_scopes,
                        encrypted_access_token
                    )
                    VALUES (
                        :id, :user_id, 'second-mailbox@example.com',
                        '[]', :token
                    )
                    """
                ),
                {
                    "id": second_account_id,
                    "user_id": second_user_id,
                    "token": b"encrypted-token",
                },
            )
            connection.execute(insert_run, {"account_id": second_account_id})
            new_run = connection.execute(
                text(
                    """
                    SELECT last_progress_at, run_generation
                    FROM sync_runs
                    WHERE oauth_account_id = :account_id
                    """
                ),
                {"account_id": second_account_id},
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
        assert {
            "companies",
            "applications",
            "application_email_links",
            "application_events",
        }.isdisjoint(inspect(engine).get_table_names())
        assert "user_id" not in {
            column["name"] for column in inspect(engine).get_columns("emails")
        }
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT COUNT(*) FROM sync_runs")
            ).scalar_one() == 2
    finally:
        engine.dispose()
