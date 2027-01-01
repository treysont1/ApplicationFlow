import calendar
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
import time
from typing import Literal, TypeVar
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
from app.integrations.llm import (
    ClassifierInferenceMetrics,
    ClassifierPerformanceReporter,
    StructuredClassifier,
)
from app.integrations.google.gmail import (
    GmailAPIError,
    GmailAdapter,
    GmailMessageContent,
    GmailMessageMetadata,
)
from app.models import Email, EmailClassification, OAuthAccount, SyncRun
from app.models.sync_run import empty_performance_metrics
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
_PERFORMANCE_METRICS_PERSIST_INTERVAL_SECONDS = 5
_T = TypeVar("_T")
_GmailStage = Literal[
    "gmail_metadata_list",
    "gmail_candidate_list",
    "gmail_metadata",
    "gmail_content",
]


class _SyncPerformance:
    def __init__(self) -> None:
        self._values = empty_performance_metrics()
        self._last_persisted_at = time.monotonic()

    def increment(self, name: str, amount: int = 1) -> None:
        self._values[name] += amount

    def add_duration(self, name: str, started_at: float) -> None:
        elapsed_ms = round((time.perf_counter() - started_at) * 1000)
        self._values[name] += max(0, elapsed_ms)

    def record_classifier_inference(
        self,
        metrics: ClassifierInferenceMetrics,
    ) -> None:
        self.increment("classifier_inference_samples")
        self.increment("classifier_prompt_tokens", metrics["prompt_tokens"])
        self.increment(
            "classifier_prompt_tokens_processed",
            metrics["prompt_tokens_processed"],
        )
        self.increment(
            "classifier_cached_prompt_tokens",
            metrics["cached_prompt_tokens"],
        )
        self.increment(
            "classifier_prompt_prefill_duration_ms",
            metrics["prompt_prefill_duration_ms"],
        )
        self.increment(
            "classifier_prompt_cache_build_duration_ms",
            metrics["prompt_cache_build_duration_ms"],
        )
        self.increment(
            "classifier_generation_tokens",
            metrics["generation_tokens"],
        )
        self.increment(
            "classifier_generation_duration_ms",
            metrics["generation_duration_ms"],
        )
        self._values["classifier_peak_memory_mb_max"] = max(
            self._values["classifier_peak_memory_mb_max"],
            metrics["peak_memory_mb"],
        )

    def record_gmail_attempt(
        self,
        stage: _GmailStage,
        started_at: float,
    ) -> None:
        self.increment(f"{stage}_attempts")
        self.add_duration(f"{stage}_duration_ms", started_at)

    def snapshot(self) -> dict[str, int]:
        return dict(self._values)

    def should_persist(self) -> bool:
        return (
            time.monotonic() - self._last_persisted_at
            >= _PERFORMANCE_METRICS_PERSIST_INTERVAL_SECONDS
        )

    def mark_persisted(self) -> None:
        self._last_persisted_at = time.monotonic()


class _MeasuredClassifier:
    def __init__(
        self,
        classifier: StructuredClassifier,
        performance: _SyncPerformance,
    ) -> None:
        self._classifier = classifier
        self._performance = performance

    def classify(self, message_text: str) -> object:
        self._performance.increment("classifier_runs")
        started_at = time.perf_counter()
        try:
            return self._classifier.classify(message_text)
        finally:
            self._performance.add_duration("classifier_duration_ms", started_at)
            if isinstance(self._classifier, ClassifierPerformanceReporter):
                metrics = self._classifier.pop_inference_metrics()
                if metrics is not None:
                    self._performance.record_classifier_inference(metrics)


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


def _normalize_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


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
        performance = _SyncPerformance()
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
                performance,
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
                            ),
                            performance,
                            "gmail_metadata_list",
                        )
                    except GmailAPIError as error:
                        error_categories.append(error.code)
                        failed_page = True
                        break

                    page_emails: list[tuple[str, datetime]] = []
                    skipped = 0
                    failed = 0
                    existing_received_at = self._existing_received_at_for_page(
                        oauth_account_id,
                        page.message_ids,
                        performance,
                    )
                    for message_id in page.message_ids:
                        self._raise_if_cancel_requested(
                            oauth_account_id,
                            run_generation,
                        )
                        received_at = existing_received_at.get(message_id)
                        if received_at is not None:
                            performance.increment("stored_metadata_reuses")
                            received_at = _normalize_utc(received_at)
                        else:
                            try:
                                metadata = self._with_retries(
                                    lambda message_id=message_id: adapter.get_message_metadata(
                                        message_id
                                    ),
                                    performance,
                                    "gmail_metadata",
                                )
                            except GmailAPIError as error:
                                failed += 1
                                error_categories.append(error.code)
                                self._persist_performance_if_due(
                                    oauth_account_id,
                                    run_generation,
                                    performance,
                                )
                                continue
                            received_at = _internal_date_to_datetime(metadata)
                        if not window_start <= received_at < window_end:
                            skipped += 1
                            self._persist_performance_if_due(
                                oauth_account_id,
                                run_generation,
                                performance,
                            )
                            continue
                        page_emails.append((message_id, received_at))
                        self._persist_performance_if_due(
                            oauth_account_id,
                            run_generation,
                            performance,
                        )

                    self._commit_page(
                        oauth_account_id,
                        run_generation,
                        page_emails,
                        messages_found=len(page.message_ids),
                        messages_skipped=skipped,
                        messages_failed=failed,
                        error_categories=error_categories,
                        performance=performance,
                    )
                    performance.mark_persisted()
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
                        performance,
                    )
                    or failed_page
                )
        except _SyncCancelled:
            return self._finish_run(
                oauth_account_id,
                run_generation,
                "cancelled",
                error_categories,
                performance,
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
            performance,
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
        performance: _SyncPerformance,
    ) -> bool:
        classifier = self._classifier
        if classifier is None:
            return False
        classification_service = ClassificationService(
            self._session_factory,
            _MeasuredClassifier(classifier, performance),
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
                        lambda: adapter.list_messages(query, page_token),
                        performance,
                        "gmail_candidate_list",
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
                            ),
                            performance,
                            "gmail_content",
                        )
                    except GmailAPIError as error:
                        error_categories.append(error.code)
                        self._persist_performance_if_due(
                            oauth_account_id,
                            run_generation,
                            performance,
                        )
                        continue
                    performance.increment("candidate_messages_checked")
                    prefilter_started_at = time.perf_counter()
                    is_candidate = message_may_be_recruiting(
                        content.classification_text
                    )
                    performance.add_duration(
                        "prefilter_duration_ms",
                        prefilter_started_at,
                    )
                    if not is_candidate:
                        self._persist_performance_if_due(
                            oauth_account_id,
                            run_generation,
                            performance,
                        )
                        continue
                    performance.increment("prefilter_matches")

                    try:
                        def write_guard(db: Session) -> None:
                            self._touch_run_progress(
                                db,
                                oauth_account_id,
                                run_generation,
                                performance,
                            )
                            performance.mark_persisted()

                        classification_service.classify_email(
                            user_id,
                            email_id,
                            content.classification_text,
                            write_guard=write_guard,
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
                    self._persist_performance_if_due(
                        oauth_account_id,
                        run_generation,
                        performance,
                    )

                self._touch_run_progress(
                    None,
                    oauth_account_id,
                    run_generation,
                    performance,
                )
                performance.mark_persisted()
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
        performance: _SyncPerformance | None = None,
    ) -> None:
        if db is None:
            with self._session_factory.begin() as progress_db:
                self._touch_run_progress(
                    progress_db,
                    oauth_account_id,
                    run_generation,
                    performance,
                )
            return
        if not self._advance_run_progress(
            db,
            oauth_account_id,
            run_generation,
            self._utc_now(),
            performance.snapshot() if performance is not None else None,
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
        performance_metrics: dict[str, int] | None = None,
    ) -> bool:
        values: dict[str, object] = {"last_progress_at": progress_at}
        if performance_metrics is not None:
            values["performance_metrics"] = performance_metrics
        result = db.execute(
            update(SyncRun)
            .where(
                SyncRun.oauth_account_id == oauth_account_id,
                SyncRun.run_generation == run_generation,
                SyncRun.status == "running",
                SyncRun.cancel_requested.is_(False),
            )
            .values(**values)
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

    def _with_retries(
        self,
        operation: Callable[[], _T],
        performance: _SyncPerformance | None = None,
        stage: _GmailStage | None = None,
    ) -> _T:
        for attempt in range(_MAX_RETRY_ATTEMPTS):
            started_at = time.perf_counter()
            try:
                result = operation()
            except GmailAPIError as error:
                if performance is not None and stage is not None:
                    performance.record_gmail_attempt(stage, started_at)
                if performance is not None:
                    performance.increment("gmail_failed_attempts")
                if not error.retryable or attempt == _MAX_RETRY_ATTEMPTS - 1:
                    raise
                delay = 0.5 * (2**attempt)
                if performance is not None:
                    performance.increment("gmail_retries")
                retry_sleep_started_at = time.perf_counter()
                try:
                    self._sleep(delay)
                finally:
                    if performance is not None:
                        performance.add_duration(
                            "gmail_retry_sleep_ms",
                            retry_sleep_started_at,
                        )
            else:
                if performance is not None and stage is not None:
                    performance.record_gmail_attempt(stage, started_at)
                return result
        raise GmailSyncError("gmail_retry_exhausted")

    def _existing_received_at_for_page(
        self,
        oauth_account_id: uuid.UUID,
        message_ids: Sequence[str],
        performance: _SyncPerformance | None = None,
    ) -> dict[str, datetime]:
        if not message_ids:
            return {}
        started_at = time.perf_counter()
        try:
            with self._session_factory() as db:
                rows = db.execute(
                    select(Email.gmail_message_id, Email.received_at).where(
                        Email.oauth_account_id == oauth_account_id,
                        Email.gmail_message_id.in_(message_ids),
                    )
                )
                if performance is not None:
                    performance.increment("stored_metadata_lookup_calls")
                return {
                    message_id: received_at
                    for message_id, received_at in rows
                }
        finally:
            if performance is not None:
                performance.add_duration(
                    "stored_metadata_lookup_duration_ms",
                    started_at,
                )

    def _persist_performance_if_due(
        self,
        oauth_account_id: uuid.UUID,
        run_generation: int,
        performance: _SyncPerformance,
    ) -> None:
        if not performance.should_persist():
            return
        self._touch_run_progress(
            None,
            oauth_account_id,
            run_generation,
            performance,
        )
        performance.mark_persisted()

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
                    performance_metrics=empty_performance_metrics(),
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
        performance: _SyncPerformance | None = None,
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
            if performance is not None:
                run.performance_metrics = performance.snapshot()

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
        performance: _SyncPerformance | None = None,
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
            values: dict[str, object] = {
                "status": status,
                "phase": "completed" if status == "completed" else run.phase,
                "current_window_start_at": (
                    None if status != "cancelled" else run.current_window_start_at
                ),
                "current_window_end_at": (
                    None if status != "cancelled" else run.current_window_end_at
                ),
                "finished_at": finished_at,
                "error_categories": updated_error_categories,
            }
            if performance is not None:
                values["performance_metrics"] = performance.snapshot()
            result = db.execute(
                update(SyncRun)
                .where(
                    SyncRun.oauth_account_id == oauth_account_id,
                    SyncRun.run_generation == run_generation,
                    SyncRun.status == "running",
                )
                .values(**values)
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
            if performance is not None:
                run.performance_metrics = performance.snapshot()
            if status == "completed":
                account.last_successful_sync_at = finished_at
            return run.to_public_dict()
