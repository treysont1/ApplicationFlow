import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from google.auth.exceptions import GoogleAuthError
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import Error as GoogleApiError
from googleapiclient.errors import HttpError
from httplib2 import HttpLib2Error
from requests.exceptions import RequestException

from app.integrations.google.validation import is_valid_email_address


_MAX_INTERNAL_DATE_MS = 253_402_300_799_999


class GmailAPIError(RuntimeError):
    def __init__(self, code: str, status_code: int | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code

    @property
    def retryable(self) -> bool:
        return self.code in {"gmail_api_unavailable", "gmail_rate_limited"} or (
            self.status_code == 408
        ) or (
            self.status_code is not None and 500 <= self.status_code < 600
        )


@dataclass(frozen=True)
class GmailMessagePage:
    message_ids: tuple[str, ...]
    next_page_token: str | None


@dataclass(frozen=True)
class GmailMessageMetadata:
    message_id: str
    internal_date_ms: int


def _is_rate_limited(error: HttpError) -> bool:
    try:
        payload = json.loads(error.content)
    except (TypeError, ValueError):
        return False
    api_error = payload.get("error") if isinstance(payload, Mapping) else None
    details = api_error.get("errors") if isinstance(api_error, Mapping) else None
    return isinstance(details, list) and any(
        isinstance(detail, Mapping)
        and detail.get("reason")
        in {"rateLimitExceeded", "userRateLimitExceeded"}
        for detail in details
    )


class GmailAdapter:
    def __init__(self, credentials: Credentials) -> None:
        self._credentials = credentials

    def _execute(self, operation: Callable[[Any], object]) -> object:
        try:
            service = build(
                "gmail",
                "v1",
                credentials=self._credentials,
                cache_discovery=False,
            )
            return operation(service)
        except HttpError as error:
            response_status = getattr(error.resp, "status", None)
            status_code = (
                response_status if isinstance(response_status, int) else None
            )
            rate_limited = status_code == 403 and _is_rate_limited(error)
            if status_code == 404:
                code = "gmail_resource_not_found"
            elif status_code == 401:
                code = "gmail_authentication_failed"
            elif status_code == 429 or rate_limited:
                code = "gmail_rate_limited"
            elif status_code == 403:
                code = "gmail_permission_denied"
            elif status_code == 408:
                code = "gmail_api_unavailable"
            elif status_code is not None and status_code >= 500:
                code = "gmail_service_unavailable"
            else:
                code = "gmail_api_failed"
            raise GmailAPIError(code, status_code) from error
        except (
            GoogleApiError,
            GoogleAuthError,
            HttpLib2Error,
            RequestException,
        ) as error:
            raise GmailAPIError("gmail_api_unavailable") from error
        except ValueError as error:
            raise GmailAPIError("gmail_api_failed") from error

    def get_profile_email(self) -> str:
        profile = self._execute(
            lambda service: service.users()
            .getProfile(userId="me", fields="emailAddress")
            .execute()
        )
        email = profile.get("emailAddress") if isinstance(profile, Mapping) else None
        if not isinstance(email, str) or not is_valid_email_address(email):
            raise GmailAPIError("gmail_profile_invalid")
        return email

    def list_messages(
        self,
        query: str,
        page_token: str | None = None,
    ) -> GmailMessagePage:
        if not isinstance(query, str) or not query.strip():
            raise GmailAPIError("gmail_query_empty")
        if page_token is not None and (
            not isinstance(page_token, str) or not page_token
        ):
            raise GmailAPIError("gmail_page_token_invalid")

        params: dict[str, object] = {
            "userId": "me",
            "q": query,
            "includeSpamTrash": True,
            "maxResults": 500,
            "fields": "messages(id),nextPageToken",
        }
        if page_token is not None:
            params["pageToken"] = page_token
        response = self._execute(
            lambda service: service.users().messages().list(**params).execute()
        )
        if not isinstance(response, Mapping):
            raise GmailAPIError("gmail_list_response_invalid")

        messages = response.get("messages", [])
        if not isinstance(messages, list):
            raise GmailAPIError("gmail_list_response_invalid")
        message_ids: list[str] = []
        for message in messages:
            message_id = message.get("id") if isinstance(message, Mapping) else None
            if not isinstance(message_id, str) or not message_id:
                raise GmailAPIError("gmail_list_response_invalid")
            message_ids.append(message_id)

        next_page_token = response.get("nextPageToken")
        if next_page_token is not None and not isinstance(next_page_token, str):
            raise GmailAPIError("gmail_list_response_invalid")
        return GmailMessagePage(
            message_ids=tuple(message_ids),
            next_page_token=next_page_token or None,
        )

    def get_message_metadata(self, message_id: str) -> GmailMessageMetadata:
        if not isinstance(message_id, str) or not message_id:
            raise GmailAPIError("gmail_message_id_invalid")
        response = self._execute(
            lambda service: service.users()
            .messages()
            .get(
                userId="me",
                id=message_id,
                format="metadata",
                fields="id,internalDate",
            )
            .execute()
        )
        if not isinstance(response, Mapping):
            raise GmailAPIError("gmail_message_metadata_invalid")

        returned_id = response.get("id")
        raw_internal_date = response.get("internalDate")
        if not isinstance(returned_id, str) or returned_id != message_id:
            raise GmailAPIError("gmail_message_metadata_invalid")
        if (
            not isinstance(raw_internal_date, str)
            or not raw_internal_date.isascii()
            or not raw_internal_date.isdigit()
            or len(raw_internal_date) > len(str(_MAX_INTERNAL_DATE_MS))
        ):
            raise GmailAPIError("gmail_message_metadata_invalid")
        internal_date_ms = int(raw_internal_date)
        if internal_date_ms > _MAX_INTERNAL_DATE_MS:
            raise GmailAPIError("gmail_message_metadata_invalid")
        return GmailMessageMetadata(
            message_id=returned_id,
            internal_date_ms=internal_date_ms,
        )
