from collections.abc import Mapping, Sequence
from difflib import SequenceMatcher
from datetime import datetime
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload, sessionmaker

from app.domain.application_history import (
    RecruitingEvent,
    derive_application_history,
    normalize_identity_value,
)
from app.domain.application_events import (
    EVENT_TYPES,
    MAX_COMPANY_LENGTH,
    MAX_PERIOD_LENGTH,
    MAX_ROLE_LENGTH,
)
from app.models import (
    Application,
    ApplicationEmailLink,
    ApplicationEvent,
    Company,
    Email,
    EmailClassification,
)

FUZZY_MATCH_THRESHOLD = 0.85


class ApplicationWorkflowError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ApplicationService:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def list_applications(self, user_id: uuid.UUID) -> list[dict[str, object]]:
        with self._session_factory() as db:
            applications = db.scalars(
                select(Application)
                .options(
                    joinedload(Application.company),
                    selectinload(Application.events),
                    selectinload(Application.email_links).joinedload(
                        ApplicationEmailLink.email
                    ),
                )
                .where(Application.user_id == user_id)
                .order_by(Application.created_at.desc(), Application.id)
            ).all()
            return [
                self._serialize_application(application, applications)
                for application in applications
            ]

    def get_application(
        self,
        user_id: uuid.UUID,
        application_id: uuid.UUID,
    ) -> dict[str, object]:
        with self._session_factory() as db:
            application = db.scalar(
                select(Application)
                .options(
                    joinedload(Application.company),
                    selectinload(Application.events),
                    selectinload(Application.email_links).joinedload(
                        ApplicationEmailLink.email
                    ),
                )
                .where(
                    Application.id == application_id,
                    Application.user_id == user_id,
                )
            )
            if application is None:
                raise ApplicationWorkflowError("application_not_found")
            possible_matches = db.scalars(
                select(Application)
                .options(joinedload(Application.company))
                .where(
                    Application.user_id == user_id,
                    Application.id != application.id,
                )
            ).all()
            return self._serialize_application(
                application,
                [application, *possible_matches],
                include_messages=True,
            )

    def merge_applications(
        self,
        user_id: uuid.UUID,
        target_id: uuid.UUID,
        source_id: uuid.UUID,
    ) -> dict[str, object]:
        if target_id == source_id:
            raise ApplicationWorkflowError("cannot_merge_application_with_self")
        with self._session_factory.begin() as db:
            target = self._owned_application(db, user_id, target_id, lock=True)
            source = self._owned_application(db, user_id, source_id, lock=True)
            target_email_ids = set(
                db.scalars(
                    select(ApplicationEmailLink.email_id).where(
                        ApplicationEmailLink.application_id == target.id
                    )
                ).all()
            )
            for link in db.scalars(
                select(ApplicationEmailLink).where(
                    ApplicationEmailLink.application_id == source.id
                )
            ).all():
                if link.email_id in target_email_ids:
                    db.delete(link)
                else:
                    link.application_id = target.id

            for event in db.scalars(
                select(ApplicationEvent).where(
                    ApplicationEvent.application_id == source.id
                )
            ).all():
                event.application_id = target.id

            db.delete(source)
            db.flush()

        return self.get_application(user_id, target_id)

    def split_application(
        self,
        user_id: uuid.UUID,
        source_id: uuid.UUID,
        company_name: str,
        role: str | None,
        internship_period: str | None,
        move_email_ids: Sequence[uuid.UUID],
        shared_email_ids: Sequence[uuid.UUID],
    ) -> dict[str, object]:
        normalized_company = normalize_identity_value(company_name)
        role_value = role.strip() if role is not None else None
        role_value = role_value or None
        normalized_role = (
            normalize_identity_value(role_value) if role_value is not None else None
        )
        period_value = (
            internship_period.strip() if internship_period is not None else None
        )
        period_value = period_value or None
        normalized_period = (
            normalize_identity_value(period_value)
            if period_value is not None
            else None
        )
        if not normalized_company:
            raise ApplicationWorkflowError("company_required")
        if (
            len(company_name.strip()) > MAX_COMPANY_LENGTH
            or len(normalized_company) > MAX_COMPANY_LENGTH
        ):
            raise ApplicationWorkflowError("company_too_long")
        if (
            role_value is not None
            and (
                len(role_value) > MAX_ROLE_LENGTH
                or len(normalized_role or "") > MAX_ROLE_LENGTH
            )
        ):
            raise ApplicationWorkflowError("role_too_long")
        if (
            period_value is not None
            and (
                len(period_value) > MAX_PERIOD_LENGTH
                or len(normalized_period or "") > MAX_PERIOD_LENGTH
            )
        ):
            raise ApplicationWorkflowError("internship_period_too_long")
        move_ids = set(move_email_ids)
        shared_ids = set(shared_email_ids)
        if move_ids & shared_ids:
            raise ApplicationWorkflowError("split_email_mode_conflict")
        if not move_ids and not shared_ids:
            raise ApplicationWorkflowError("split_requires_emails")

        with self._session_factory.begin() as db:
            source = self._owned_application(db, user_id, source_id, lock=True)
            selected_ids = move_ids | shared_ids
            links = db.scalars(
                select(ApplicationEmailLink).where(
                    ApplicationEmailLink.application_id == source.id,
                    ApplicationEmailLink.email_id.in_(selected_ids),
                )
            ).all()
            if {link.email_id for link in links} != selected_ids:
                raise ApplicationWorkflowError("application_email_not_found")

            company = self._get_or_create_company(
                db,
                user_id,
                company_name.strip(),
                normalized_company,
            )
            if normalized_role is not None and normalized_period is not None:
                existing = db.scalar(
                    select(Application.id).where(
                        Application.user_id == user_id,
                        Application.company_id == company.id,
                        Application.role_normalized == normalized_role,
                        Application.internship_period_normalized == normalized_period,
                    )
                )
                if existing is not None:
                    raise ApplicationWorkflowError("application_identity_exists")

            new_application = self._new_application(
                db,
                user_id,
                company,
                role_value,
                normalized_role,
                period_value,
                normalized_period,
            )
            db.flush()
            for email_id in move_ids:
                link = next(link for link in links if link.email_id == email_id)
                db.delete(link)
                db.add(
                    ApplicationEmailLink(
                        application_id=new_application.id,
                        email_id=email_id,
                        user_id=user_id,
                        link_origin="manual",
                    )
                )
                for event in db.scalars(
                    select(ApplicationEvent).where(
                        ApplicationEvent.application_id == source.id,
                        ApplicationEvent.email_id == email_id,
                    )
                ).all():
                    event.application_id = new_application.id

            if shared_ids:
                source_events = db.scalars(
                    select(ApplicationEvent).where(
                        ApplicationEvent.application_id == source.id,
                        ApplicationEvent.email_id.in_(shared_ids),
                    )
                ).all()
                superseded_ids = {
                    event.supersedes_event_id
                    for event in source_events
                    if event.supersedes_event_id is not None
                }
                for email_id in shared_ids:
                    db.add(
                        ApplicationEmailLink(
                            application_id=new_application.id,
                            email_id=email_id,
                            user_id=user_id,
                            link_origin="manual",
                        )
                    )
                    for event in source_events:
                        if (
                            event.email_id == email_id
                            and event.event_action == "record"
                            and event.event_type is not None
                            and event.id not in superseded_ids
                        ):
                            db.add(
                                ApplicationEvent(
                                    application_id=new_application.id,
                                    user_id=user_id,
                                    email_id=email_id,
                                    classification_id=event.classification_id,
                                    event_type=event.event_type,
                                    interview_round=event.interview_round,
                                    occurred_at=event.occurred_at,
                                    event_action="record",
                                    origin="manual",
                                )
                            )
            db.flush()
            remaining_email_id = db.scalar(
                select(ApplicationEmailLink.email_id)
                .where(ApplicationEmailLink.application_id == source.id)
                .limit(1)
            )
            remaining_event_id = db.scalar(
                select(ApplicationEvent.id)
                .where(ApplicationEvent.application_id == source.id)
                .limit(1)
            )
            if remaining_email_id is None and remaining_event_id is None:
                db.delete(source)
            new_application_id = new_application.id

        return self.get_application(user_id, new_application_id)

    def correct_event(
        self,
        user_id: uuid.UUID,
        application_id: uuid.UUID,
        event_id: uuid.UUID,
        event_type: str | None,
        interview_round: int | None,
        occurred_at: datetime | None,
        *,
        retract: bool,
    ) -> dict[str, object]:
        if retract:
            if event_type is not None or interview_round is not None or occurred_at is not None:
                raise ApplicationWorkflowError("invalid_event_correction")
            action = "retract"
        else:
            self._validate_event(event_type, interview_round, occurred_at)
            action = "record"

        with self._session_factory.begin() as db:
            application = self._owned_application(
                db,
                user_id,
                application_id,
                lock=True,
            )
            event = db.scalar(
                select(ApplicationEvent)
                .where(
                    ApplicationEvent.id == event_id,
                    ApplicationEvent.application_id == application.id,
                    ApplicationEvent.user_id == user_id,
                )
                .with_for_update()
            )
            if event is None or event.event_type is None:
                raise ApplicationWorkflowError("event_not_found")
            was_superseded = db.scalar(
                select(ApplicationEvent.id)
                .where(ApplicationEvent.supersedes_event_id == event.id)
                .limit(1)
            )
            if was_superseded is not None:
                raise ApplicationWorkflowError("event_already_superseded")
            db.add(
                ApplicationEvent(
                    application_id=application.id,
                    user_id=user_id,
                    email_id=event.email_id,
                    classification_id=event.classification_id,
                    event_type=event_type if action == "record" else None,
                    interview_round=(
                        interview_round if action == "record" else None
                    ),
                    occurred_at=occurred_at if action == "record" else None,
                    event_action=action,
                    origin="manual",
                    supersedes_event_id=event.id,
                )
            )
            db.flush()

        return self.get_application(user_id, application_id)

    @staticmethod
    def record_classification(
        db: Session,
        user_id: uuid.UUID,
        email: Email,
        classification: EmailClassification,
    ) -> None:
        if classification.review_status not in {"accepted", "corrected"}:
            return
        result = (
            classification.human_correction
            if classification.human_correction is not None
            else classification.ai_result
        )
        if not isinstance(result, Mapping) or result.get("is_recruiting_related") is not True:
            return
        company_name = result.get("company")
        role = result.get("role")
        internship_period = result.get("internship_period")
        event_type = result.get("event_type")
        interview_round = result.get("interview_round")
        if (
            not isinstance(company_name, str)
            or not normalize_identity_value(company_name)
            or not isinstance(event_type, str)
            or event_type not in EVENT_TYPES
            or (role is not None and not isinstance(role, str))
            or (
                internship_period is not None
                and not isinstance(internship_period, str)
            )
            or (event_type == "interview" and (
                type(interview_round) is not int or interview_round < 1
            ))
            or (event_type != "interview" and interview_round is not None)
        ):
            raise ApplicationWorkflowError("confirmed_classification_invalid")
        if (
            len(company_name.strip()) > MAX_COMPANY_LENGTH
            or len(normalize_identity_value(company_name)) > MAX_COMPANY_LENGTH
            or (
                isinstance(role, str)
                and (
                    len(role.strip()) > MAX_ROLE_LENGTH
                    or len(normalize_identity_value(role)) > MAX_ROLE_LENGTH
                )
            )
            or (
                isinstance(internship_period, str)
                and (
                    len(internship_period.strip()) > MAX_PERIOD_LENGTH
                    or len(normalize_identity_value(internship_period))
                    > MAX_PERIOD_LENGTH
                )
            )
        ):
            raise ApplicationWorkflowError("confirmed_classification_invalid")

        existing_link = db.scalar(
            select(ApplicationEmailLink)
            .join(Application, Application.id == ApplicationEmailLink.application_id)
            .where(
                ApplicationEmailLink.email_id == email.id,
                Application.user_id == user_id,
            )
            .limit(1)
        )
        if existing_link is not None:
            return

        normalized_company = normalize_identity_value(company_name)
        company = ApplicationService._get_or_create_company(
            db,
            user_id,
            company_name.strip(),
            normalized_company,
        )
        normalized_role = normalize_identity_value(role) if role else None
        normalized_period = (
            normalize_identity_value(internship_period)
            if internship_period
            else None
        )
        application = None
        if normalized_role is not None and normalized_period is not None:
            application = db.scalar(
                select(Application).where(
                    Application.user_id == user_id,
                    Application.company_id == company.id,
                    Application.role_normalized == normalized_role,
                    Application.internship_period_normalized == normalized_period,
                )
            )
        if application is None:
            application = ApplicationService._new_application(
                db,
                user_id,
                company,
                role.strip() if isinstance(role, str) else None,
                normalized_role,
                (
                    internship_period.strip()
                    if isinstance(internship_period, str)
                    else None
                ),
                normalized_period,
            )
            db.add(application)
            db.flush()

        db.add(
            ApplicationEmailLink(
                application_id=application.id,
                email_id=email.id,
                user_id=user_id,
                link_origin="classification",
            )
        )
        db.add(
            ApplicationEvent(
                application_id=application.id,
                user_id=user_id,
                email_id=email.id,
                classification_id=classification.id,
                event_type=event_type,
                interview_round=interview_round,
                occurred_at=email.received_at,
                event_action="record",
                origin="classification",
            )
        )

    @staticmethod
    def _get_or_create_company(
        db: Session,
        user_id: uuid.UUID,
        name: str,
        normalized_name: str,
    ) -> Company:
        company = db.scalar(
            select(Company).where(
                Company.user_id == user_id,
                Company.normalized_name == normalized_name,
            )
        )
        if company is None:
            company = Company(
                user_id=user_id,
                name=name,
                normalized_name=normalized_name,
            )
            db.add(company)
            db.flush()
        return company

    @staticmethod
    def _new_application(
        db: Session,
        user_id: uuid.UUID,
        company: Company,
        role: str | None,
        role_normalized: str | None,
        internship_period: str | None,
        period_normalized: str | None,
    ) -> Application:
        application = Application(
            user_id=user_id,
            company_id=company.id,
            role=role,
            role_normalized=role_normalized,
            internship_period=internship_period,
            internship_period_normalized=period_normalized,
        )
        db.add(application)
        return application

    @staticmethod
    def _validate_event(
        event_type: str | None,
        interview_round: int | None,
        occurred_at: datetime | None,
    ) -> None:
        if event_type not in EVENT_TYPES or occurred_at is None:
            raise ApplicationWorkflowError("invalid_event_correction")
        if occurred_at.tzinfo is None or occurred_at.utcoffset() is None:
            raise ApplicationWorkflowError("invalid_event_correction")
        if event_type == "interview":
            if type(interview_round) is not int or interview_round < 1:
                raise ApplicationWorkflowError("invalid_event_correction")
        elif interview_round is not None:
            raise ApplicationWorkflowError("invalid_event_correction")

    @staticmethod
    def _owned_application(
        db: Session,
        user_id: uuid.UUID,
        application_id: uuid.UUID,
        *,
        lock: bool = False,
    ) -> Application:
        statement = (
            select(Application)
            .options(joinedload(Application.company))
            .where(
                Application.id == application_id,
                Application.user_id == user_id,
            )
        )
        if lock:
            statement = statement.with_for_update()
        application = db.scalar(statement)
        if application is None:
            raise ApplicationWorkflowError("application_not_found")
        return application

    @staticmethod
    def _serialize_application(
        application: Application,
        possible_matches_from: Sequence[Application],
        *,
        include_messages: bool = False,
    ) -> dict[str, object]:
        events = list(application.events)
        superseded_ids = {
            event.supersedes_event_id
            for event in events
            if event.supersedes_event_id is not None
        }
        active_events = [
            event
            for event in events
            if event.event_action == "record"
            and event.event_type is not None
            and event.id not in superseded_ids
        ]
        history = derive_application_history(
            [
                RecruitingEvent(
                    event_type=event.event_type or "",
                    interview_round=event.interview_round,
                    occurred_at=event.occurred_at,
                )
                for event in active_events
                if event.occurred_at is not None
            ]
        )
        source_event_counts: dict[uuid.UUID, int] = {}
        for event in active_events:
            if event.email_id is not None:
                source_event_counts[event.email_id] = (
                    source_event_counts.get(event.email_id, 0) + 1
                )
        data_quality_issues = set(history.data_quality_issues)
        if any(count > 1 for count in source_event_counts.values()):
            data_quality_issues.add("duplicate_source_email_events")
        possible_matches = ApplicationService._possible_matches(
            application,
            possible_matches_from,
        )
        result: dict[str, object] = {
            "id": str(application.id),
            "company_id": str(application.company_id),
            "company": application.company.name,
            "role": application.role,
            "internship_period": application.internship_period,
            "is_incomplete": application.is_incomplete,
            "current_status": history.current_status,
            "data_quality_issues": sorted(data_quality_issues),
            "possible_matches": possible_matches,
            "events": [
                {
                    "id": str(event.id),
                    "event_type": event.event_type,
                    "interview_round": event.interview_round,
                    "occurred_at": (
                        event.occurred_at.isoformat()
                        if event.occurred_at is not None
                        else None
                    ),
                    "event_action": event.event_action,
                    "origin": event.origin,
                    "supersedes_event_id": (
                        str(event.supersedes_event_id)
                        if event.supersedes_event_id is not None
                        else None
                    ),
                    "is_superseded": event.id in superseded_ids,
                }
                for event in sorted(
                    events,
                    key=lambda item: (
                        item.occurred_at is None,
                        item.occurred_at or item.created_at,
                        item.created_at,
                    ),
                )
            ],
        }
        if include_messages:
            result["emails"] = [
                {
                    "id": str(link.email.id),
                    "received_at": link.email.received_at.isoformat(),
                    "link_origin": link.link_origin,
                }
                for link in sorted(
                    application.email_links,
                    key=lambda item: (item.email.received_at, str(item.email.id)),
                )
            ]
        return result

    @staticmethod
    def _possible_matches(
        application: Application,
        candidates: Sequence[Application],
    ) -> list[dict[str, object]]:
        if (
            application.role_normalized is None
            or application.internship_period_normalized is None
        ):
            return []
        matches: list[dict[str, object]] = []
        for candidate in candidates:
            if (
                candidate.id == application.id
                or candidate.role_normalized is None
                or candidate.internship_period_normalized is None
            ):
                continue
            score = sum(
                SequenceMatcher(a=left, b=right).ratio()
                for left, right in (
                    (
                        application.company.normalized_name,
                        candidate.company.normalized_name,
                    ),
                    (application.role_normalized, candidate.role_normalized),
                    (
                        application.internship_period_normalized,
                        candidate.internship_period_normalized,
                    ),
                )
            ) / 3
            if score >= FUZZY_MATCH_THRESHOLD:
                matches.append(
                    {
                        "application_id": str(candidate.id),
                        "company": candidate.company.name,
                        "role": candidate.role,
                        "internship_period": candidate.internship_period,
                        "similarity": round(score, 3),
                    }
                )
        return sorted(matches, key=lambda item: -float(item["similarity"]))
