import calendar
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
import time
from typing import TypeVar
import uuid

from sqlalchemy import false, select, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, sessionmaker

from app.domain.message_prefilter import (
    GMAIL_PREFILTER_PHRASES,
    GMAIL_PREFILTER_TERMS,
    message_may_be_recruiting,
)
from app.integrations.llm import StructuredClassifier
from app.integrations.google.gmail import (
    GmailAPIError,
    GmailAdapter,
    GmailMessageContent,
    GmailMessageMetadata,
)
from app.models import Email, EmailClassification, OAuthAccount, SyncRun
from app.security.tokens import TokenCipher
from app.services.classification import (
    ClassificationService,
    ClassificationWorkflowError,
)
from app.services.google_tokens import TokenLifecycleError, TokenLifecycleService


DEFAULT_LOOKBACK_MONTHS = 6
MAX_LOOKBACK_MONTHS = 24
_MAX_RETRY_ATTEMPTS = 3
_SYNC_STALE_AFTER = timedelta(minutes=60)
_SYNC_WINDOW = timedelta(days=7)
_T = TypeVar("_T")


class GmailSyncError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class _SyncCancelled(Exception):
    pass


def _subtract_months(value: datetime, months: int) -> datetime:
    month_index = value.month - 1 - months
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def _internal_date_to_datetime(metadata: GmailMessageMetadata) -> datetime:
    seconds, milliseconds = divmod(metadata.internal_date_ms, 1000)
    return datetime.fromtimestamp(seconds, UTC) + timedelta(
        milliseconds=milliseconds
    )


def _gmail_search_query(start_at: datetime, end_at: datetime) -> str:
    after_seconds = int(start_at.timestamp()) - 1
    before_seconds = int(end_at.timestamp()) + 1
    return f"after:{after_seconds} before:{before_seconds}"


def _gmail_candidate_search_query(start_at: datetime, end_at: datetime) -> str:
    search_terms = [
        *GMAIL_PREFILTER_TERMS,
        *(f'"{phrase}"' for phrase in GMAIL_PREFILTER_PHRASES),
    ]
    date_query = _gmail_search_query(start_at, end_at)
    return f"{date_query} {{{' '.join(search_terms)}}}"


def _date_windows(
    start_at: datetime,
    end_at: datetime,
) -> Sequence[tuple[datetime, datetime]]:
    windows: list[tuple[datetime, datetime]] = []
    window_start = start_at
    while window_start < end_at:
        window_end = min(window_start + _SYNC_WINDOW, end_at)
        windows.append((window_start, window_end))
        window_start = window_end
    return windows


def request_sync_cancellation(
    session_factory: sessionmaker[Session],
    user_id: uuid.UUID,
) -> dict[str, object]:
    with session_factory.begin() as db:
        account = db.scalar(
            select(OAuthAccount).where(OAuthAccount.user_id == user_id)
        )
        if account is None:
            raise GmailSyncError("google_account_not_found")
        run = db.scalar(
            select(SyncRun).where(SyncRun.oauth_account_id == account.id)
        )
        if run is None:
            raise GmailSyncError("sync_not_running")
        if run.status == "cancelled" and run.cancel_requested:
            return run.to_public_dict()
        if run.status != "running":
            raise GmailSyncError("sync_not_running")

        run.cancel_requested = True
        run.last_progress_at = datetime.now(UTC)
        db.flush()
        return run.to_public_dict()


class GmailSyncService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        token_cipher: TokenCipher,
        google_config: Mapping[str, object],
        *,
        classifier: StructuredClassifier | None = None,
        clock: Callable[[], datetime] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._session_factory = session_factory
        self._token_cipher = token_cipher
        self._google_config = google_config
        self._classifier = classifier
        self._clock = clock or (lambda: datetime.now(UTC))
        self._sleep = sleep

    def run_sync(
        self,
        user_id: uuid.UUID,
        lookback_months: int = DEFAULT_LOOKBACK_MONTHS,
        confirm_extended_lookback: bool = False,
    ) -> dict[str, object]:
        if (
            isinstance(lookback_months, bool)
            or not isinstance(lookback_months, int)
            or not 1 <= lookback_months <= MAX_LOOKBACK_MONTHS
        ):
            raise GmailSyncError("invalid_lookback_months")
        if not isinstance(confirm_extended_lookback, bool):
            raise GmailSyncError("invalid_lookback_confirmation")
        if (
            lookback_months > DEFAULT_LOOKBACK_MONTHS
            and not confirm_extended_lookback
        ):
            raise GmailSyncError("extended_lookback_confirmation_required")

        end_at = self._utc_now()
        start_at = _subtract_months(end_at, lookback_months)
        oauth_account_id, run_generation = self._start_run(
            user_id,
            start_at,
            end_at,
        )

        try:
            credentials = TokenLifecycleService(
                self._session_factory,
                self._token_cipher,
                self._google_config,
            ).get_fresh_credentials(user_id)
        except TokenLifecycleError as error:
            return self._finish_run(
                oauth_account_id,
                run_generation,
                "failed",
                [error.code],
            )

        pages_processed = 0
        failed_page = False
        error_categories: list[str] = []
        try:
            adapter = GmailAdapter(credentials)
            for window_start, window_end in _date_windows(start_at, end_at):
                self._set_window(
                    oauth_account_id,
                    run_generation,
                    "metadata",
                    window_start,
                    window_end,
                )
                page_token: str | None = None
                seen_page_tokens: set[str] = set()

                while True:
                    self._raise_if_cancel_requested(
                        oauth_account_id,
                        run_generation,
                    )
                    try:
                        page = self._with_retries(
                            lambda: adapter.list_messages(
                                _gmail_search_query(window_start, window_end),
                                page_token,
                            )
                        )
                    except GmailAPIError as error:
                        error_categories.append(error.code)
                        failed_page = True
                        break

                    page_emails: list[tuple[str, datetime]] = []
                    skipped = 0
                    failed = 0
                    for message_id in page.message_ids:
                        self._raise_if_cancel_requested(
                            oauth_account_id,
                            run_generation,
                        )
                        try:
                            metadata = self._with_retries(
                                lambda message_id=message_id: adapter.get_message_metadata(
                                    message_id
                                )
                            )
                        except GmailAPIError as error:
                            failed += 1
                            error_categories.append(error.code)
                            continue

                        received_at = _internal_date_to_datetime(metadata)
                        if not window_start <= received_at < window_end:
                            skipped += 1
                            continue
                        page_emails.append((metadata.message_id, received_at))

                    self._commit_page(
                        oauth_account_id,
                        run_generation,
                        page_emails,
                        messages_found=len(page.message_ids),
                        messages_skipped=skipped,
                        messages_failed=failed,
                        error_categories=error_categories,
                    )
                    pages_processed += 1

                    next_page_token = page.next_page_token
                    if next_page_token is None:
                        break
                    if next_page_token in seen_page_tokens:
                        error_categories.append("gmail_pagination_repeated")
                        failed_page = True
                        break
                    seen_page_tokens.add(next_page_token)
                    page_token = next_page_token

                if failed_page:
                    break
                self._complete_window(
                    oauth_account_id,
                    run_generation,
                    "metadata",
                    window_end,
                )

            if self._classifier is not None:
                self._begin_classification(
                    oauth_account_id,
                    run_generation,
                    start_at,
                )
                failed_page = (
                    self._classify_candidate_messages(
                        adapter,
                        user_id,
                        oauth_account_id,
                        run_generation,
                        start_at,
                        end_at,
                        error_categories,
                    )
                    or failed_page
                )
        except _SyncCancelled:
            return self._finish_run(
                oauth_account_id,
                run_generation,
                "cancelled",
                error_categories,
            )

        if failed_page or error_categories:
            status = "partial" if pages_processed else "failed"
        else:
            status = "completed"
        return self._finish_run(
            oauth_account_id,
            run_generation,
            status,
            error_categories,
        )

    def _classify_candidate_messages(
        self,
        adapter: GmailAdapter,
        user_id: uuid.UUID,
        oauth_account_id: uuid.UUID,
        run_generation: int,
        start_at: datetime,
        end_at: datetime,
        error_categories: list[str],
    ) -> bool:
        classifier = self._classifier
        if classifier is None:
            return False
        classification_service = ClassificationService(
            self._session_factory,
            classifier,
            require_human_review=True,
        )
        for window_start, window_end in _date_windows(start_at, end_at):
            self._set_window(
                oauth_account_id,
                run_generation,
                "classification",
                window_start,
                window_end,
            )
            query = _gmail_candidate_search_query(window_start, window_end)
            page_token: str | None = None
            seen_page_tokens: set[str] = set()
            seen_message_ids: set[str] = set()

            while True:
                self._raise_if_cancel_requested(oauth_account_id, run_generation)
                try:
                    page = self._with_retries(
                        lambda: adapter.list_messages(query, page_token)
                    )
                except GmailAPIError as error:
                    error_categories.append(error.code)
                    return True

                for message_id in page.message_ids:
                    self._raise_if_cancel_requested(
                        oauth_account_id,
                        run_generation,
                    )
                    if message_id in seen_message_ids:
                        continue
                    seen_message_ids.add(message_id)
                    email_id = self._unclassified_email_id(
                        oauth_account_id,
                        message_id,
                    )
                    if email_id is None:
                        continue

                    try:
                        content = self._with_retries(
                            lambda message_id=message_id: adapter.get_message_content(
                                message_id
                            )
                        )
                    except GmailAPIError as error:
                        error_categories.append(error.code)
                        continue
                    if not message_may_be_recruiting(content.classification_text):
                        continue

                    try:
                        classification_service.classify_email(
                            user_id,
                            email_id,
                            content.classification_text,
                            write_guard=lambda db: self._touch_run_progress(
                                db,
                                oauth_account_id,
                                run_generation,
                            ),
                        )
                    except ClassificationWorkflowError as error:
                        error_categories.append(error.code)
                        if error.code in {
                            "classification_provider_unavailable",
                            "mlx_dependency_missing",
                            "mlx_inference_failed",
                            "mlx_model_load_failed",
                            "sync_run_not_active",
                        }:
                            return True

                self._touch_run_progress(
                    None,
                    oauth_account_id,
                    run_generation,
                )
                next_page_token = page.next_page_token
                if next_page_token is None:
                    break
                if next_page_token in seen_page_tokens:
                    error_categories.append("gmail_pagination_repeated")
                    return True
                seen_page_tokens.add(next_page_token)
                page_token = next_page_token

            self._complete_window(
                oauth_account_id,
                run_generation,
                "classification",
                window_end,
            )

        return False

    def _touch_run_progress(
        self,
        db: Session | None,
        oauth_account_id: uuid.UUID,
        run_generation: int,
    ) -> None:
        if db is None:
            with self._session_factory.begin() as progress_db:
                self._touch_run_progress(
                    progress_db,
                    oauth_account_id,
                    run_generation,
                )
            return
        if not self._advance_run_progress(
            db,
            oauth_account_id,
            run_generation,
            self._utc_now(),
        ):
            run = db.scalar(
                select(SyncRun).where(
                    SyncRun.oauth_account_id == oauth_account_id,
                    SyncRun.run_generation == run_generation,
                    SyncRun.status == "running",
                )
            )
            if run is not None and run.cancel_requested:
                raise _SyncCancelled()
            raise ClassificationWorkflowError("sync_run_not_active")

    @staticmethod
    def _advance_run_progress(
        db: Session,
        oauth_account_id: uuid.UUID,
        run_generation: int,
        progress_at: datetime,
    ) -> bool:
        result = db.execute(
            update(SyncRun)
            .where(
                SyncRun.oauth_account_id == oauth_account_id,
                SyncRun.run_generation == run_generation,
                SyncRun.status == "running",
                SyncRun.cancel_requested.is_(False),
            )
            .values(last_progress_at=progress_at)
        )
        return result.rowcount == 1

    def _unclassified_email_id(
        self,
        oauth_account_id: uuid.UUID,
        message_id: str,
    ) -> uuid.UUID | None:
        with self._session_factory() as db:
            row = db.execute(
                select(Email.id, EmailClassification.id)
                .outerjoin(
                    EmailClassification,
                    EmailClassification.email_id == Email.id,
                )
                .where(
                    Email.oauth_account_id == oauth_account_id,
                    Email.gmail_message_id == message_id,
                )
            ).one_or_none()
            if row is None or row[1] is not None:
                return None
            return row[0]

    def _with_retries(self, operation: Callable[[], _T]) -> _T:
        for attempt in range(_MAX_RETRY_ATTEMPTS):
            try:
                return operation()
            except GmailAPIError as error:
                if not error.retryable or attempt == _MAX_RETRY_ATTEMPTS - 1:
                    raise
                self._sleep(0.5 * (2**attempt))
        raise GmailSyncError("gmail_retry_exhausted")

    def _utc_now(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise GmailSyncError("sync_clock_timezone_required")
        return now.astimezone(UTC)

    def _raise_if_cancel_requested(
        self,
        oauth_account_id: uuid.UUID,
        run_generation: int,
    ) -> None:
        with self._session_factory() as db:
            run = db.scalar(
                select(SyncRun).where(
                    SyncRun.oauth_account_id == oauth_account_id,
                    SyncRun.run_generation == run_generation,
                    SyncRun.status == "running",
                )
            )
            if run is None:
                raise GmailSyncError("sync_run_not_active")
            if run.cancel_requested:
                raise _SyncCancelled()

    def _set_window(
        self,
        oauth_account_id: uuid.UUID,
        run_generation: int,
        phase: str,
        window_start: datetime,
        window_end: datetime,
    ) -> None:
        with self._session_factory.begin() as db:
            result = db.execute(
                update(SyncRun)
                .where(
                    SyncRun.oauth_account_id == oauth_account_id,
                    SyncRun.run_generation == run_generation,
                    SyncRun.status == "running",
                    SyncRun.cancel_requested.is_(False),
                )
                .values(
                    phase=phase,
                    current_window_start_at=window_start,
                    current_window_end_at=window_end,
                    last_progress_at=self._utc_now(),
                )
            )
            if result.rowcount != 1:
                self._raise_cancel_or_inactive(
                    db,
                    oauth_account_id,
                    run_generation,
                )

    def _begin_classification(
        self,
        oauth_account_id: uuid.UUID,
        run_generation: int,
        start_at: datetime,
    ) -> None:
        with self._session_factory.begin() as db:
            result = db.execute(
                update(SyncRun)
                .where(
                    SyncRun.oauth_account_id == oauth_account_id,
                    SyncRun.run_generation == run_generation,
                    SyncRun.status == "running",
                    SyncRun.cancel_requested.is_(False),
                )
                .values(
                    phase="classification",
                    classification_covered_through_at=start_at,
                    current_window_start_at=None,
                    current_window_end_at=None,
                    last_progress_at=self._utc_now(),
                )
            )
            if result.rowcount != 1:
                self._raise_cancel_or_inactive(
                    db,
                    oauth_account_id,
                    run_generation,
                )

    def _complete_window(
        self,
        oauth_account_id: uuid.UUID,
        run_generation: int,
        phase: str,
        window_end: datetime,
    ) -> None:
        coverage_field = (
            SyncRun.metadata_covered_through_at
            if phase == "metadata"
            else SyncRun.classification_covered_through_at
        )
        with self._session_factory.begin() as db:
            result = db.execute(
                update(SyncRun)
                .where(
                    SyncRun.oauth_account_id == oauth_account_id,
                    SyncRun.run_generation == run_generation,
                    SyncRun.status == "running",
                    SyncRun.cancel_requested.is_(False),
                )
                .values(
                    {
                        coverage_field.key: window_end,
                        "current_window_start_at": None,
                        "current_window_end_at": None,
                        "last_progress_at": self._utc_now(),
                    }
                )
            )
            if result.rowcount != 1:
                self._raise_cancel_or_inactive(
                    db,
                    oauth_account_id,
                    run_generation,
                )

    @staticmethod
    def _raise_cancel_or_inactive(
        db: Session,
        oauth_account_id: uuid.UUID,
        run_generation: int,
    ) -> None:
        run = db.scalar(
            select(SyncRun).where(
                SyncRun.oauth_account_id == oauth_account_id,
                SyncRun.run_generation == run_generation,
                SyncRun.status == "running",
            )
        )
        if run is not None and run.cancel_requested:
            raise _SyncCancelled()
        raise GmailSyncError("sync_run_not_active")

    def _start_run(
        self,
        user_id: uuid.UUID,
        start_at: datetime,
        end_at: datetime,
    ) -> tuple[uuid.UUID, int]:
        with self._session_factory.begin() as db:
            account = db.scalar(
                select(OAuthAccount)
                .where(OAuthAccount.user_id == user_id)
                .with_for_update()
            )
            if account is None:
                raise GmailSyncError("google_account_not_found")
            if account.connection_status != "connected":
                raise GmailSyncError("reauthorization_required")

            run = db.scalar(
                select(SyncRun)
                .where(SyncRun.oauth_account_id == account.id)
                .with_for_update()
            )
            if run is not None and run.status == "running":
                last_progress_at = run.last_progress_at
                if last_progress_at.tzinfo is None:
                    last_progress_at = last_progress_at.replace(tzinfo=UTC)
                if (
                    end_at - last_progress_at.astimezone(UTC)
                    <= _SYNC_STALE_AFTER
                ):
                    raise GmailSyncError("sync_already_running")

            if run is None:
                values = {
                    "oauth_account_id": account.id,
                    "requested_start_at": start_at,
                    "requested_end_at": end_at,
                    "status": "running",
                    "started_at": end_at,
                    "last_progress_at": end_at,
                    "phase": "metadata",
                    "metadata_covered_through_at": start_at,
                    "classification_covered_through_at": None,
                    "current_window_start_at": None,
                    "current_window_end_at": None,
                    "cancel_requested": False,
                    "run_generation": 1,
                    "error_categories": [],
                }
                dialect = db.get_bind().dialect.name
                if dialect == "postgresql":
                    statement = postgresql_insert(SyncRun).values(**values)
                elif dialect == "sqlite":
                    statement = sqlite_insert(SyncRun).values(**values)
                else:
                    raise GmailSyncError("unsupported_database_dialect")
                result = db.execute(
                    statement.on_conflict_do_nothing(
                        index_elements=[SyncRun.oauth_account_id]
                    )
                )
                if result.rowcount != 1:
                    raise GmailSyncError("sync_already_running")
                return account.id, 1

            next_generation = run.run_generation + 1
            result = db.execute(
                update(SyncRun)
                .where(
                    SyncRun.oauth_account_id == account.id,
                    SyncRun.run_generation == run.run_generation,
                    SyncRun.status == run.status,
                    SyncRun.last_progress_at == run.last_progress_at,
                )
                .values(
                    requested_start_at=start_at,
                    requested_end_at=end_at,
                    status="running",
                    started_at=end_at,
                    last_progress_at=end_at,
                    phase="metadata",
                    metadata_covered_through_at=start_at,
                    classification_covered_through_at=None,
                    current_window_start_at=None,
                    current_window_end_at=None,
                    cancel_requested=False,
                    run_generation=next_generation,
                    finished_at=None,
                    pages_processed=0,
                    messages_found=0,
                    messages_inserted=0,
                    messages_duplicate=0,
                    messages_skipped=0,
                    messages_failed=0,
                    error_categories=[],
                )
            )
            if result.rowcount != 1:
                raise GmailSyncError("sync_already_running")
            return account.id, next_generation

    def _commit_page(
        self,
        oauth_account_id: uuid.UUID,
        run_generation: int,
        page_emails: Sequence[tuple[str, datetime]],
        *,
        messages_found: int,
        messages_skipped: int,
        messages_failed: int,
        error_categories: Sequence[str],
    ) -> None:
        progress_at = self._utc_now()
        with self._session_factory.begin() as db:
            account = db.scalar(
                select(OAuthAccount)
                .where(OAuthAccount.id == oauth_account_id)
                .with_for_update()
            )
            if account is None:
                raise GmailSyncError("google_account_not_found")
            if not self._advance_run_progress(
                db,
                oauth_account_id,
                run_generation,
                progress_at,
            ):
                self._raise_cancel_or_inactive(
                    db,
                    oauth_account_id,
                    run_generation,
                )
            run = db.scalar(
                select(SyncRun)
                .where(
                    SyncRun.oauth_account_id == oauth_account_id,
                    SyncRun.run_generation == run_generation,
                    SyncRun.status == "running",
                )
            )
            if run is None:
                raise GmailSyncError("sync_run_not_active")

            inserted = 0
            duplicates = 0
            for message_id, received_at in page_emails:
                if self._insert_email(
                    db,
                    oauth_account_id,
                    account.user_id,
                    message_id,
                    received_at,
                ):
                    inserted += 1
                else:
                    duplicates += 1

            run.pages_processed += 1
            run.messages_found += messages_found
            run.messages_inserted += inserted
            run.messages_duplicate += duplicates
            run.messages_skipped += messages_skipped
            run.messages_failed += messages_failed
            run.error_categories = list(
                dict.fromkeys([*run.error_categories, *error_categories])
            )

    def _insert_email(
        self,
        db: Session,
        oauth_account_id: uuid.UUID,
        user_id: uuid.UUID,
        message_id: str,
        received_at: datetime,
    ) -> bool:
        values = {
            "oauth_account_id": oauth_account_id,
            "user_id": user_id,
            "gmail_message_id": message_id,
            "received_at": received_at,
        }
        dialect = db.get_bind().dialect.name
        if dialect == "postgresql":
            statement = postgresql_insert(Email).values(**values)
        elif dialect == "sqlite":
            statement = sqlite_insert(Email).values(**values)
        else:
            raise GmailSyncError("unsupported_database_dialect")
        statement = statement.on_conflict_do_nothing(
            index_elements=[Email.oauth_account_id, Email.gmail_message_id]
        )
        return db.execute(statement).rowcount == 1

    def _finish_run(
        self,
        oauth_account_id: uuid.UUID,
        run_generation: int,
        status: str,
        error_categories: Sequence[str],
    ) -> dict[str, object]:
        finished_at = self._utc_now()
        with self._session_factory.begin() as db:
            account = db.scalar(
                select(OAuthAccount)
                .where(OAuthAccount.id == oauth_account_id)
                .with_for_update()
            )
            if account is None:
                raise GmailSyncError("google_account_not_found")
            run = db.scalar(
                select(SyncRun)
                .where(
                    SyncRun.oauth_account_id == oauth_account_id,
                    SyncRun.run_generation == run_generation,
                    SyncRun.status == "running",
                )
                .with_for_update()
            )
            if run is None:
                raise GmailSyncError("sync_run_not_active")
            if run.cancel_requested:
                status = "cancelled"
            updated_error_categories = list(
                dict.fromkeys([*run.error_categories, *error_categories])
            )
            result = db.execute(
                update(SyncRun)
                .where(
                    SyncRun.oauth_account_id == oauth_account_id,
                    SyncRun.run_generation == run_generation,
                    SyncRun.status == "running",
                )
                .values(
                    status=status,
                    phase="completed" if status == "completed" else run.phase,
                    current_window_start_at=None if status != "cancelled" else run.current_window_start_at,
                    current_window_end_at=None if status != "cancelled" else run.current_window_end_at,
                    finished_at=finished_at,
                    error_categories=updated_error_categories,
                )
            )
            if result.rowcount != 1:
                self._raise_cancel_or_inactive(
                    db,
                    oauth_account_id,
                    run_generation,
                )
            run.status = status
            run.finished_at = finished_at
            run.error_categories = updated_error_categories
            if status == "completed":
                account.last_successful_sync_at = finished_at
            return run.to_public_dict()
