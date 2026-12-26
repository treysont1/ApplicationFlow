from typing import Any

import pytest
from google.oauth2.credentials import Credentials
from googleapiclient.errors import HttpError
from httplib2 import Response
from requests.exceptions import ConnectionError as RequestsConnectionError

from app.integrations.google.gmail import (
    GmailAPIError,
    GmailAdapter,
)


class FakeResource:
    def __init__(self, response: object) -> None:
        self._response = response

    def execute(self) -> object:
        return self._response


class FakeMessages:
    def __init__(self, response: object, calls: list[tuple[str, dict[str, Any]]]) -> None:
        self._response = response
        self._calls = calls

    def list(self, **kwargs: Any) -> FakeResource:
        self._calls.append(("list", kwargs))
        return FakeResource(self._response)

    def get(self, **kwargs: Any) -> FakeResource:
        self._calls.append(("get", kwargs))
        return FakeResource(self._response)


class FakeUsers:
    def __init__(
        self,
        messages: FakeMessages,
        profile: object,
        calls: list[tuple[str, dict[str, Any]]],
    ) -> None:
        self._messages = messages
        self._profile = profile
        self._calls = calls

    def messages(self) -> FakeMessages:
        return self._messages

    def getProfile(self, **kwargs: Any) -> FakeResource:
        self._calls.append(("profile", kwargs))
        return FakeResource(self._profile)


class FakeService:
    def __init__(self, users: FakeUsers) -> None:
        self._users = users

    def users(self) -> FakeUsers:
        return self._users


def _adapter(
    monkeypatch: pytest.MonkeyPatch,
    *,
    message_response: object | None = None,
    profile_response: object | None = None,
    calls: list[tuple[str, dict[str, Any]]] | None = None,
) -> GmailAdapter:
    recorded_calls = calls if calls is not None else []
    messages = FakeMessages(
        message_response if message_response is not None else {},
        recorded_calls,
    )
    service = FakeService(
        FakeUsers(
            messages,
            profile_response
            if profile_response is not None
            else {"emailAddress": "user@example.com"},
            recorded_calls,
        )
    )
    monkeypatch.setattr(
        "app.integrations.google.gmail.build",
        lambda *args, **kwargs: service,
    )
    return GmailAdapter(credentials=Credentials(token="unused"))


def test_get_profile_email_uses_gmail_adapter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    adapter = _adapter(monkeypatch, calls=calls)

    assert adapter.get_profile_email() == "user@example.com"
    assert calls == [
        ("profile", {"userId": "me", "fields": "emailAddress"})
    ]


def test_list_messages_includes_spam_and_returns_page_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    adapter = _adapter(
        monkeypatch,
        message_response={
            "messages": [{"id": "message-1"}, {"id": "message-2"}],
            "nextPageToken": "next-page",
        },
        calls=calls,
    )

    page = adapter.list_messages("newer_than:6m", "previous-page")

    assert page.message_ids == ("message-1", "message-2")
    assert page.next_page_token == "next-page"
    assert calls == [
        (
            "list",
            {
                "userId": "me",
                "q": "newer_than:6m",
                "includeSpamTrash": True,
                "maxResults": 500,
                "fields": "messages(id),nextPageToken",
                "pageToken": "previous-page",
            },
        )
    ]


def test_get_message_metadata_requests_metadata_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    adapter = _adapter(
        monkeypatch,
        message_response={"id": "message-1", "internalDate": "1766380800000"},
        calls=calls,
    )

    metadata = adapter.get_message_metadata("message-1")

    assert metadata.message_id == "message-1"
    assert metadata.internal_date_ms == 1766380800000
    assert calls == [
        (
            "get",
            {
                "userId": "me",
                "id": "message-1",
                "format": "metadata",
                "fields": "id,internalDate",
            },
        )
    ]


@pytest.mark.parametrize(
    "response",
    [
        {"id": "different-message", "internalDate": "1000"},
        {"id": "message-1", "internalDate": "not-a-date"},
        {"id": "message-1", "internalDate": "-1"},
        {"id": "message-1", "internalDate": "999999999999999"},
        {"id": "message-1", "internalDate": 1000},
        {"id": "message-1", "internalDate": "1.5"},
    ],
)
def test_get_message_metadata_rejects_malformed_provider_data(
    monkeypatch: pytest.MonkeyPatch,
    response: object,
) -> None:
    adapter = _adapter(monkeypatch, message_response=response)

    with pytest.raises(GmailAPIError, match="gmail_message_metadata_invalid"):
        adapter.get_message_metadata("message-1")


def test_gmail_adapter_rejects_invalid_profile_email(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = _adapter(
        monkeypatch,
        profile_response={"emailAddress": "not an email"},
    )

    with pytest.raises(GmailAPIError, match="gmail_profile_invalid"):
        adapter.get_profile_email()


def test_gmail_adapter_classifies_rate_limits_without_exposing_provider_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider_error = HttpError(
        Response({"status": "403"}),
        b'{"error":{"errors":[{"reason":"userRateLimitExceeded"}]}}',
    )

    def fail_request(*args: object, **kwargs: object) -> object:
        raise provider_error

    monkeypatch.setattr("app.integrations.google.gmail.build", fail_request)
    adapter = GmailAdapter(credentials=Credentials(token="unused"))

    with pytest.raises(GmailAPIError) as error:
        adapter.list_messages("newer_than:6m")

    assert error.value.code == "gmail_rate_limited"
    assert error.value.retryable is True
    assert "userRateLimitExceeded" not in str(error.value)


def test_gmail_adapter_marks_network_failures_retryable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_request(*args: object, **kwargs: object) -> object:
        raise RequestsConnectionError("private connection detail")

    monkeypatch.setattr("app.integrations.google.gmail.build", fail_request)
    adapter = GmailAdapter(credentials=Credentials(token="unused"))

    with pytest.raises(GmailAPIError) as error:
        adapter.list_messages("newer_than:6m")

    assert error.value.code == "gmail_api_unavailable"
    assert error.value.retryable is True
    assert "private connection detail" not in str(error.value)


def test_gmail_adapter_marks_http_408_retryable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider_error = HttpError(Response({"status": "408"}), b"")

    def fail_request(*args: object, **kwargs: object) -> object:
        raise provider_error

    monkeypatch.setattr("app.integrations.google.gmail.build", fail_request)
    adapter = GmailAdapter(credentials=Credentials(token="unused"))

    with pytest.raises(GmailAPIError) as error:
        adapter.list_messages("newer_than:6m")

    assert error.value.code == "gmail_api_unavailable"
    assert error.value.status_code == 408
    assert error.value.retryable is True
