from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier, Event
import uuid

import pytest
from cryptography.fernet import Fernet
from google.oauth2.credentials import Credentials
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker

from app.database import Base, create_database_engine, create_session_factory
from app.domain.message_prefilter import GMAIL_PREFILTER_TERMS
from app.integrations.google.gmail import (
    GmailAPIError,
    GmailAdapter,
    GmailMessageContent,
    GmailMessageMetadata,
    GmailMessagePage,
)
from app.models import Email, EmailClassification, OAuthAccount, SyncRun, User
from app.security.tokens import TokenCipher
from app.services.gmail_sync import (
    GmailSyncError,
    GmailSyncService,
    request_sync_cancellation,
)


@pytest.fixture(autouse=True)
def use_one_window_for_existing_sync_scenarios(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.services.gmail_sync._SYNC_WINDOW",
        timedelta(days=365 * 3),
    )


@pytest.fixture
def sync_context() -> Iterator[
    tuple[sessionmaker[Session], TokenCipher, uuid.UUID]
]:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = create_session_factory(engine)
    token_cipher = TokenCipher(Fernet.generate_key().decode("ascii"))

    with session_factory.begin() as db:
        user = User(
            google_subject="google-subject",
            verified_email="person@example.com",
        )
        db.add(user)
        db.flush()
        account = OAuthAccount(
            user_id=user.id,
            gmail_email="mailbox@example.com",
            granted_scopes=[
                "openid",
                "email",
                "https://www.googleapis.com/auth/gmail.readonly",
            ],
            encrypted_access_token=token_cipher.encrypt("access-token"),
            encrypted_refresh_token=token_cipher.encrypt("refresh-token"),
            access_token_expires_at=datetime(2099, 1, 1, tzinfo=UTC),
            connection_status="connected",
        )
        db.add(account)
        db.flush()
        user_id = user.id

    yield session_factory, token_cipher, user_id
    engine.dispose()


@pytest.fixture
def file_sync_context(
    tmp_path: Path,
) -> Iterator[
    tuple[sessionmaker[Session], TokenCipher, uuid.UUID]
]:
    database_path = tmp_path / "sync.sqlite"
    engine = create_database_engine(f"sqlite+pysqlite:///{database_path}")
    Base.metadata.create_all(engine)
    session_factory = create_session_factory(engine)
    token_cipher = TokenCipher(Fernet.generate_key().decode("ascii"))

    with session_factory.begin() as db:
        user = User(
            google_subject="google-subject",
            verified_email="person@example.com",
        )
        db.add(user)
        db.flush()
        account = OAuthAccount(
            user_id=user.id,
            gmail_email="mailbox@example.com",
            granted_scopes=[
                "openid",
                "email",
                "https://www.googleapis.com/auth/gmail.readonly",
            ],
            encrypted_access_token=token_cipher.encrypt("access-token"),
            encrypted_refresh_token=token_cipher.encrypt("refresh-token"),
            access_token_expires_at=datetime(2099, 1, 1, tzinfo=UTC),
            connection_status="connected",
        )
        db.add(account)
        db.flush()
        user_id = user.id

    yield session_factory, token_cipher, user_id
    engine.dispose()


def _install_fake_google(
    monkeypatch: pytest.MonkeyPatch,
    pages: dict[str | None, GmailMessagePage],
    metadata: dict[str, GmailMessageMetadata | GmailAPIError],
    calls: list[tuple[str, str | None]],
    metadata_calls: list[str] | None = None,
) -> type[GmailAdapter]:
    monkeypatch.setattr(
        "app.services.gmail_sync.TokenLifecycleService.get_fresh_credentials",
        lambda self, user_id: Credentials(token="access-token"),
    )

    class FakeGmailAdapter(GmailAdapter):
        def __init__(self, credentials: Credentials) -> None:
            pass

        def list_messages(
            self,
            query: str,
            page_token: str | None = None,
        ) -> GmailMessagePage:
            calls.append((query, page_token))
            return pages[page_token]

        def get_message_metadata(self, message_id: str) -> GmailMessageMetadata:
            if metadata_calls is not None:
                metadata_calls.append(message_id)
            result = metadata[message_id]
            if isinstance(result, GmailAPIError):
                raise result
            return result

    monkeypatch.setattr(
        "app.services.gmail_sync.GmailAdapter",
        FakeGmailAdapter,
    )
    return FakeGmailAdapter


def _metadata(message_id: str, received_at: datetime) -> GmailMessageMetadata:
    epoch_milliseconds = (
        int(received_at.timestamp()) * 1000 + received_at.microsecond // 1000
    )
    return GmailMessageMetadata(message_id, epoch_milliseconds)


def test_sync_paginates_filters_exact_utc_window_and_deduplicates(
    sync_context: tuple[sessionmaker[Session], TokenCipher, uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_factory, token_cipher, user_id = sync_context
    now = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    calls: list[tuple[str, str | None]] = []
    metadata_calls: list[str] = []
    _install_fake_google(
        monkeypatch,
        pages={
            None: GmailMessagePage(("in-range-1", "too-old"), "next-page"),
            "next-page": GmailMessagePage(("in-range-2", "in-range-1"), None),
        },
        metadata={
            "in-range-1": _metadata(
                "in-range-1",
                datetime(2026, 7, 1, 10, 0, tzinfo=UTC),
            ),
            "too-old": _metadata(
                "too-old",
                datetime(2026, 6, 22, 11, 59, tzinfo=UTC),
            ),
            "in-range-2": _metadata(
                "in-range-2",
                datetime(2026, 9, 1, 10, 0, tzinfo=UTC),
            ),
        },
        calls=calls,
        metadata_calls=metadata_calls,
    )
    service = GmailSyncService(
        session_factory,
        token_cipher,
        {
            "GOOGLE_CLIENT_ID": "client-id",
            "GOOGLE_CLIENT_SECRET": "client-secret",
        },
        clock=lambda: now,
        sleep=lambda _: None,
    )

    first_run = service.run_sync(user_id)

    assert first_run["status"] == "completed"
    assert first_run["pages_processed"] == 2
    assert first_run["messages_found"] == 4
    assert first_run["messages_inserted"] == 2
    assert first_run["messages_duplicate"] == 1
    assert first_run["messages_skipped"] == 1
    assert first_run["performance_metrics"]["gmail_metadata_attempts"] == 3
    assert first_run["performance_metrics"]["stored_metadata_reuses"] == 1
    assert calls[0][1] is None
    assert calls[1][1] == "next-page"
    expected_start = datetime(2026, 6, 22, 12, 0, tzinfo=UTC)
    expected_query = (
        f"after:{int(expected_start.timestamp()) - 1} "
        f"before:{int(now.timestamp()) + 1}"
    )
    assert all(query == expected_query for query, _ in calls)

    repeated_run = service.run_sync(user_id)

    assert repeated_run["status"] == "completed"
    assert repeated_run["messages_inserted"] == 0
    assert repeated_run["messages_duplicate"] == 3
    assert repeated_run["performance_metrics"]["gmail_metadata_attempts"] == 1
    assert repeated_run["performance_metrics"]["stored_metadata_reuses"] == 3
    assert metadata_calls.count("in-range-1") == 1
    assert metadata_calls.count("in-range-2") == 1
    with session_factory() as db:
        emails = db.scalars(select(Email).order_by(Email.gmail_message_id)).all()
        sync_run = db.get(SyncRun, emails[0].oauth_account_id)
        account = db.scalar(select(OAuthAccount))
    assert [email.gmail_message_id for email in emails] == [
        "in-range-1",
        "in-range-2",
    ]
    assert emails[0].received_at.replace(tzinfo=UTC) == datetime(
        2026, 7, 1, 10, 0, tzinfo=UTC
    )
    assert set(Email.__table__.columns.keys()) == {
        "id",
        "oauth_account_id",
        "user_id",
        "gmail_message_id",
        "received_at",
        "created_at",
    }
    assert sync_run.messages_duplicate == 3
    assert account.last_successful_sync_at is not None


def test_extended_lookback_requires_confirmation_and_has_a_24_month_cap(
    sync_context: tuple[sessionmaker[Session], TokenCipher, uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_factory, token_cipher, user_id = sync_context
    now = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    _install_fake_google(
        monkeypatch,
        pages={None: GmailMessagePage((), None)},
        metadata={},
        calls=[],
    )
    service = GmailSyncService(
        session_factory,
        token_cipher,
        {
            "GOOGLE_CLIENT_ID": "client-id",
            "GOOGLE_CLIENT_SECRET": "client-secret",
        },
        clock=lambda: now,
        sleep=lambda _: None,
    )

    with pytest.raises(
        GmailSyncError,
        match="extended_lookback_confirmation_required",
    ):
        service.run_sync(user_id, lookback_months=24)

    with session_factory() as db:
        assert db.scalar(select(SyncRun)) is None

    result = service.run_sync(
        user_id,
        lookback_months=24,
        confirm_extended_lookback=True,
    )

    assert result["requested_start_at"] == datetime(
        2024,
        12,
        22,
        12,
        0,
        tzinfo=UTC,
    ).isoformat()
    with pytest.raises(GmailSyncError, match="invalid_lookback_months"):
        service.run_sync(user_id, lookback_months=25, confirm_extended_lookback=True)


@pytest.mark.parametrize(
    ("minutes_since_progress", "should_recover"),
    [(60, False), (61, True)],
)
def test_sync_recovers_only_runs_stale_for_more_than_sixty_minutes(
    sync_context: tuple[sessionmaker[Session], TokenCipher, uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
    minutes_since_progress: int,
    should_recover: bool,
) -> None:
    session_factory, token_cipher, user_id = sync_context
    now = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    _install_fake_google(
        monkeypatch,
        pages={None: GmailMessagePage((), None)},
        metadata={},
        calls=[],
    )
    with session_factory.begin() as db:
        account = db.scalar(select(OAuthAccount))
        assert account is not None
        last_progress_at = now - timedelta(minutes=minutes_since_progress)
        db.add(
            SyncRun(
                oauth_account_id=account.id,
                requested_start_at=now - timedelta(days=180),
                requested_end_at=now,
                status="running",
                started_at=last_progress_at,
                last_progress_at=last_progress_at,
                error_categories=[],
            )
        )
    service = GmailSyncService(
        session_factory,
        token_cipher,
        {
            "GOOGLE_CLIENT_ID": "client-id",
            "GOOGLE_CLIENT_SECRET": "client-secret",
        },
        clock=lambda: now,
        sleep=lambda _: None,
    )

    if not should_recover:
        with pytest.raises(GmailSyncError, match="sync_already_running"):
            service.run_sync(user_id)
        return

    result = service.run_sync(user_id)

    assert result["status"] == "completed"
    assert result["last_progress_at"] == now.isoformat()


def test_sqlite_rejects_overlapping_sync_while_active(
    file_sync_context: tuple[
        sessionmaker[Session],
        TokenCipher,
        uuid.UUID,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_factory, token_cipher, user_id = file_sync_context
    adapter_type = _install_fake_google(
        monkeypatch,
        pages={None: GmailMessagePage((), None)},
        metadata={},
        calls=[],
    )
    request_started = Event()
    release_request = Event()

    class BlockingGmailAdapter(adapter_type):
        def list_messages(
            self,
            query: str,
            page_token: str | None = None,
        ) -> GmailMessagePage:
            request_started.set()
            if not release_request.wait(timeout=10):
                raise TimeoutError("Timed out waiting to release fake Gmail.")
            return super().list_messages(query, page_token)

    monkeypatch.setattr(
        "app.services.gmail_sync.GmailAdapter",
        BlockingGmailAdapter,
    )
    service = GmailSyncService(
        session_factory,
        token_cipher,
        {},
        clock=lambda: datetime(2026, 12, 22, 12, 0, tzinfo=UTC),
        sleep=lambda _: None,
    )

    with ThreadPoolExecutor(max_workers=1) as executor:
        first_run = executor.submit(service.run_sync, user_id)
        try:
            assert request_started.wait(timeout=10)
            with pytest.raises(
                GmailSyncError,
                match="sync_already_running",
            ):
                service.run_sync(user_id)
        finally:
            release_request.set()
        result = first_run.result(timeout=10)

    assert result["status"] == "completed"


@pytest.mark.parametrize(
    ("has_stale_run", "expected_generation"),
    [(False, 1), (True, 2)],
)
def test_sqlite_allows_only_one_concurrent_run_claim(
    file_sync_context: tuple[
        sessionmaker[Session],
        TokenCipher,
        uuid.UUID,
    ],
    has_stale_run: bool,
    expected_generation: int,
) -> None:
    session_factory, token_cipher, user_id = file_sync_context
    now = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    stale_at = now - timedelta(minutes=61)
    with session_factory.begin() as db:
        account = db.scalar(select(OAuthAccount))
        assert account is not None
        account_id = account.id
        if has_stale_run:
            db.add(
                SyncRun(
                    oauth_account_id=account.id,
                    requested_start_at=now - timedelta(days=180),
                    requested_end_at=now,
                    status="running",
                    started_at=stale_at,
                    last_progress_at=stale_at,
                    run_generation=1,
                    error_categories=[],
                )
            )
    service = GmailSyncService(
        session_factory,
        token_cipher,
        {},
        clock=lambda: now,
        sleep=lambda _: None,
    )
    stale_run_reads = Barrier(2)

    def synchronize_stale_run_reads(
        connection: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        if (
            statement.lstrip().lower().startswith("select")
            and "from sync_runs" in statement.lower()
        ):
            stale_run_reads.wait(timeout=10)

    event.listen(
        session_factory.kw["bind"],
        "after_cursor_execute",
        synchronize_stale_run_reads,
    )

    def attempt_recovery() -> tuple[str, object]:
        try:
            result = service._start_run(
                user_id,
                now - timedelta(days=180),
                now,
            )
            return "started", result
        except GmailSyncError as error:
            return "rejected", error.code

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: attempt_recovery(), range(2)))

    assert sorted(result[0] for result in results) == ["rejected", "started"]
    assert next(
        result[1] for result in results if result[0] == "rejected"
    ) == "sync_already_running"
    assert next(
        result[1] for result in results if result[0] == "started"
    ) == (account_id, expected_generation)


def test_recovered_run_fences_writes_from_the_previous_worker(
    sync_context: tuple[sessionmaker[Session], TokenCipher, uuid.UUID],
) -> None:
    session_factory, token_cipher, user_id = sync_context
    now = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    last_progress_at = now - timedelta(minutes=61)
    with session_factory.begin() as db:
        account = db.scalar(select(OAuthAccount))
        assert account is not None
        account_id = account.id
        db.add(
            SyncRun(
                oauth_account_id=account_id,
                requested_start_at=now - timedelta(days=180),
                requested_end_at=now,
                status="running",
                started_at=last_progress_at,
                last_progress_at=last_progress_at,
                run_generation=1,
                error_categories=[],
            )
        )
    service = GmailSyncService(
        session_factory,
        token_cipher,
        {},
        clock=lambda: now,
        sleep=lambda _: None,
    )

    recovered_account_id, current_generation = service._start_run(
        user_id,
        now - timedelta(days=180),
        now,
    )

    assert recovered_account_id == account_id
    assert current_generation == 2
    with pytest.raises(GmailSyncError, match="sync_run_not_active"):
        service._commit_page(
            account_id,
            1,
            [],
            messages_found=0,
            messages_skipped=0,
            messages_failed=0,
            error_categories=[],
        )
    with pytest.raises(GmailSyncError, match="sync_run_not_active"):
        service._finish_run(account_id, 1, "completed", [])

    service._commit_page(
        account_id,
        current_generation,
        [],
        messages_found=0,
        messages_skipped=0,
        messages_failed=0,
        error_categories=[],
    )
    result = service._finish_run(account_id, current_generation, "completed", [])

    assert result["status"] == "completed"
    with session_factory() as db:
        current_run = db.get(SyncRun, account_id)
        assert current_run.run_generation == 2
        assert current_run.pages_processed == 1


def test_sync_retries_transient_calls_and_reports_per_message_failures(
    sync_context: tuple[sessionmaker[Session], TokenCipher, uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_factory, token_cipher, user_id = sync_context
    calls: list[tuple[str, str | None]] = []
    sleeps: list[float] = []
    adapter_type = _install_fake_google(
        monkeypatch,
        pages={
            None: GmailMessagePage(("unavailable-message",), None),
        },
        metadata={
            "unavailable-message": GmailAPIError("gmail_permission_denied", 403),
        },
        calls=calls,
    )
    list_attempts = 0

    class RetryingGmailAdapter(adapter_type):
        def list_messages(
            self,
            query: str,
            page_token: str | None = None,
        ) -> GmailMessagePage:
            nonlocal list_attempts
            list_attempts += 1
            if list_attempts < 3:
                raise GmailAPIError("gmail_rate_limited", 429)
            return super().list_messages(query, page_token)

    monkeypatch.setattr(
        "app.services.gmail_sync.GmailAdapter",
        RetryingGmailAdapter,
    )
    service = GmailSyncService(
        session_factory,
        token_cipher,
        {
            "GOOGLE_CLIENT_ID": "client-id",
            "GOOGLE_CLIENT_SECRET": "client-secret",
        },
        clock=lambda: datetime(2026, 12, 22, 12, 0, tzinfo=UTC),
        sleep=sleeps.append,
    )

    result = service.run_sync(user_id)

    assert list_attempts == 3
    assert sleeps == [0.5, 1.0]
    assert result["status"] == "partial"
    assert result["messages_failed"] == 1
    assert result["error_categories"] == ["gmail_permission_denied"]
    assert result["performance_metrics"]["gmail_metadata_list_attempts"] == 3
    assert result["performance_metrics"]["gmail_metadata_attempts"] == 1
    assert result["performance_metrics"]["gmail_retries"] == 2
    assert result["performance_metrics"]["gmail_failed_attempts"] == 3
    assert result["performance_metrics"]["gmail_retry_sleep_ms"] < 1500


def test_sync_classifies_only_keyword_candidates_and_skips_already_classified(
    sync_context: tuple[sessionmaker[Session], TokenCipher, uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_factory, token_cipher, user_id = sync_context
    now = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    query_calls: list[str] = []
    content_calls: list[str] = []
    classifier_inputs: list[str] = []

    class FakeGmailAdapter(GmailAdapter):
        def __init__(self, credentials: Credentials) -> None:
            pass

        def list_messages(
            self,
            query: str,
            page_token: str | None = None,
        ) -> GmailMessagePage:
            query_calls.append(query)
            if "{" in query:
                return GmailMessagePage(("candidate",), None)
            return GmailMessagePage(("candidate", "metadata-only"), None)

        def get_message_metadata(self, message_id: str) -> GmailMessageMetadata:
            return _metadata(
                message_id,
                datetime(2026, 7, 1, 10, 0, tzinfo=UTC),
            )

        def get_message_content(self, message_id: str) -> GmailMessageContent:
            content_calls.append(message_id)
            return GmailMessageContent(
                message_id,
                "Recruiting <jobs@example.com>",
                "Application update",
                "Your application is under review.",
            )

    class FakeClassifier:
        def classify(self, message_text: str) -> object:
            classifier_inputs.append(message_text)
            return {
                "is_recruiting_related": True,
                "company": "Example Corp",
                "role": "Software Engineering Intern",
                "internship_period": "Summer 2027",
                "event_type": "application_received",
                "interview_round": None,
                "confidence": 0.99,
            }

        def pop_inference_metrics(self) -> dict[str, int]:
            return {
                "prompt_tokens": 120,
                "prompt_tokens_processed": 100,
                "cached_prompt_tokens": 20,
                "prompt_prefill_duration_ms": 2000,
                "prompt_cache_build_duration_ms": 15,
                "generation_tokens": 20,
                "generation_duration_ms": 1000,
                "peak_memory_mb": 3200,
            }

    monkeypatch.setattr(
        "app.services.gmail_sync.TokenLifecycleService.get_fresh_credentials",
        lambda self, actual_user_id: Credentials(token="access-token"),
    )
    monkeypatch.setattr(
        "app.services.gmail_sync.GmailAdapter",
        FakeGmailAdapter,
    )
    service = GmailSyncService(
        session_factory,
        token_cipher,
        {
            "GOOGLE_CLIENT_ID": "client-id",
            "GOOGLE_CLIENT_SECRET": "client-secret",
        },
        classifier=FakeClassifier(),
        clock=lambda: now,
        sleep=lambda _: None,
    )

    first_run = service.run_sync(user_id)
    second_run = service.run_sync(user_id)

    assert first_run["status"] == "completed"
    assert first_run["messages_inserted"] == 2
    assert first_run["performance_metrics"]["classifier_runs"] == 1
    assert first_run["performance_metrics"]["gmail_content_attempts"] == 1
    assert first_run["performance_metrics"]["candidate_messages_checked"] == 1
    assert first_run["performance_metrics"]["prefilter_matches"] == 1
    assert first_run["performance_metrics"]["classifier_inference_samples"] == 1
    assert first_run["performance_metrics"]["classifier_prompt_tokens"] == 120
    assert (
        first_run["performance_metrics"]["classifier_prompt_tokens_processed"]
        == 100
    )
    assert (
        first_run["performance_metrics"]["classifier_cached_prompt_tokens"] == 20
    )
    assert (
        first_run["performance_metrics"]["classifier_prompt_prefill_duration_ms"]
        == 2000
    )
    assert (
        first_run["performance_metrics"]["classifier_prompt_cache_build_duration_ms"]
        == 15
    )
    assert first_run["performance_metrics"]["classifier_generation_tokens"] == 20
    assert (
        first_run["performance_metrics"]["classifier_generation_duration_ms"]
        == 1000
    )
    assert (
        first_run["performance_metrics"]["classifier_peak_memory_mb_max"] == 3200
    )
    assert second_run["status"] == "completed"
    assert second_run["messages_duplicate"] == 2
    assert second_run["performance_metrics"]["stored_metadata_reuses"] == 2
    assert second_run["performance_metrics"]["classifier_runs"] == 0
    assert len(query_calls) == 4
    assert "{" not in query_calls[0]
    assert "{application" in query_calls[1]
    assert all(term in query_calls[1] for term in GMAIL_PREFILTER_TERMS)
    assert '"under review"' in query_calls[1]
    assert content_calls == ["candidate"]
    assert len(classifier_inputs) == 1
    assert "Your application is under review." in classifier_inputs[0]

    with session_factory() as db:
        classifications = db.scalars(select(EmailClassification)).all()
        email_ids = db.scalars(
            select(Email.gmail_message_id).order_by(Email.gmail_message_id)
        ).all()
    assert email_ids == ["candidate", "metadata-only"]
    assert len(classifications) == 1
    assert classifications[0].review_status == "review_required"
    assert classifications[0].review_reasons == ["human_review_required"]
    assert "Your application is under review." not in str(
        classifications[0].ai_result
    )


def test_sync_tracks_completed_date_windows_for_both_phases(
    sync_context: tuple[sessionmaker[Session], TokenCipher, uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_factory, token_cipher, user_id = sync_context
    monkeypatch.setattr(
        "app.services.gmail_sync._SYNC_WINDOW",
        timedelta(days=7),
    )
    now = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    queries: list[str] = []

    class EmptyGmailAdapter(GmailAdapter):
        def __init__(self, credentials: Credentials) -> None:
            pass

        def list_messages(
            self,
            query: str,
            page_token: str | None = None,
        ) -> GmailMessagePage:
            queries.append(query)
            return GmailMessagePage((), None)

    class FakeClassifier:
        def classify(self, message_text: str) -> object:
            raise AssertionError("Empty windows should not classify messages.")

    monkeypatch.setattr(
        "app.services.gmail_sync.TokenLifecycleService.get_fresh_credentials",
        lambda self, actual_user_id: Credentials(token="access-token"),
    )
    monkeypatch.setattr(
        "app.services.gmail_sync.GmailAdapter",
        EmptyGmailAdapter,
    )
    service = GmailSyncService(
        session_factory,
        token_cipher,
        {
            "GOOGLE_CLIENT_ID": "client-id",
            "GOOGLE_CLIENT_SECRET": "client-secret",
        },
        classifier=FakeClassifier(),
        clock=lambda: now,
        sleep=lambda _: None,
    )

    result = service.run_sync(user_id, lookback_months=1)

    window_count = 5
    assert result["status"] == "completed"
    assert result["phase"] == "completed"
    assert result["metadata_covered_through_at"] == result["requested_end_at"]
    assert (
        result["classification_covered_through_at"]
        == result["requested_end_at"]
    )
    assert result["current_window_start_at"] is None
    assert len(queries) == window_count * 2
    assert all(
        "{" not in query for query in queries[:window_count]
    )
    assert all("{" in query for query in queries[window_count:])


def test_sync_cancellation_preserves_completed_windows_and_saved_messages(
    sync_context: tuple[sessionmaker[Session], TokenCipher, uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_factory, token_cipher, user_id = sync_context
    monkeypatch.setattr(
        "app.services.gmail_sync._SYNC_WINDOW",
        timedelta(days=7),
    )
    now = datetime(2026, 7, 22, 12, 0, tzinfo=UTC)
    calls = 0

    class CancellingGmailAdapter(GmailAdapter):
        def __init__(self, credentials: Credentials) -> None:
            pass

        def list_messages(
            self,
            query: str,
            page_token: str | None = None,
        ) -> GmailMessagePage:
            nonlocal calls
            calls += 1
            if calls == 2:
                request_sync_cancellation(session_factory, user_id)
            return GmailMessagePage(
                ("saved-message",) if calls == 1 else (),
                None,
            )

        def get_message_metadata(self, message_id: str) -> GmailMessageMetadata:
            return _metadata(
                message_id,
                datetime(2026, 6, 25, 10, 0, tzinfo=UTC),
            )

    monkeypatch.setattr(
        "app.services.gmail_sync.TokenLifecycleService.get_fresh_credentials",
        lambda self, actual_user_id: Credentials(token="access-token"),
    )
    monkeypatch.setattr(
        "app.services.gmail_sync.GmailAdapter",
        CancellingGmailAdapter,
    )
    service = GmailSyncService(
        session_factory,
        token_cipher,
        {
            "GOOGLE_CLIENT_ID": "client-id",
            "GOOGLE_CLIENT_SECRET": "client-secret",
        },
        clock=lambda: now,
        sleep=lambda _: None,
    )

    result = service.run_sync(user_id, lookback_months=1)

    with session_factory() as db:
        emails = db.scalars(select(Email)).all()
    assert result["status"] == "cancelled"
    assert result["cancel_requested"] is True
    assert result["metadata_covered_through_at"] == datetime(
        2026, 6, 29, 12, 0, tzinfo=UTC
    ).isoformat()
    assert result["current_window_start_at"] == datetime(
        2026, 6, 29, 12, 0, tzinfo=UTC
    ).isoformat()
    assert [email.gmail_message_id for email in emails] == ["saved-message"]
