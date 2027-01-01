import base64
from typing import Any

import pytest
from google.oauth2.credentials import Credentials
from googleapiclient.errors import HttpError
from httplib2 import Response
from requests.exceptions import ConnectionError as RequestsConnectionError

from app.domain.message_prefilter import message_may_be_recruiting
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


def _encoded_body(value: str) -> str:
    return (
        base64.urlsafe_b64encode(value.encode("utf-8"))
        .decode("ascii")
        .rstrip("=")
    )


def test_get_profile_email_uses_gmail_adapter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    adapter = _adapter(monkeypatch, calls=calls)

    assert adapter.get_profile_email() == "user@example.com"
    assert calls == [
        ("profile", {"userId": "me", "fields": "emailAddress"})
    ]


def test_gmail_adapter_reuses_service_for_multiple_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    service = FakeService(
        FakeUsers(
            FakeMessages({"messages": []}, calls),
            {"emailAddress": "user@example.com"},
            calls,
        )
    )
    builds: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def build_service(*args: object, **kwargs: object) -> FakeService:
        builds.append((args, kwargs))
        return service

    monkeypatch.setattr(
        "app.integrations.google.gmail.build",
        build_service,
    )
    adapter = GmailAdapter(credentials=Credentials(token="unused"))

    assert adapter.get_profile_email() == "user@example.com"
    assert adapter.list_messages("newer_than:6m").message_ids == ()
    assert len(builds) == 1
    assert len(calls) == 2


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


def test_get_message_content_prefers_plain_text_and_exposes_only_classification_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    adapter = _adapter(
        monkeypatch,
        message_response={
            "id": "message-1",
            "payload": {
                "mimeType": "multipart/alternative",
                "headers": [
                    {"name": "From", "value": "Recruiting <jobs@example.com>"},
                    {"name": "Subject", "value": "Internship application update"},
                ],
                "parts": [
                    {
                        "mimeType": "text/plain",
                        "body": {
                            "data": _encoded_body(
                                "Your application is under review."
                            )
                        },
                    },
                    {
                        "mimeType": "text/html",
                        "body": {"data": _encoded_body("<p>HTML alternative</p>")},
                    },
                ],
            },
        },
        calls=calls,
    )

    content = adapter.get_message_content("message-1")

    assert content.sender == "Recruiting <jobs@example.com>"
    assert content.subject == "Internship application update"
    assert content.body_text == "Your application is under review."
    assert content.classification_text == (
        '{"sender": "Recruiting <jobs@example.com>", '
        '"subject": "Internship application update", '
        '"body": "Your application is under review."}'
    )
    assert message_may_be_recruiting(content.classification_text)
    assert calls == [
        (
            "get",
            {
                "userId": "me",
                "id": "message-1",
                "format": "full",
                "fields": "id,payload",
            },
        )
    ]


def test_get_message_content_extracts_html_and_skips_attachment_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = _adapter(
        monkeypatch,
        message_response={
            "id": "message-1",
            "payload": {
                "mimeType": "multipart/mixed",
                "headers": [],
                "parts": [
                    {
                        "mimeType": "multipart/alternative",
                        "parts": [
                            {
                                "mimeType": "text/html",
                                "body": {
                                    "data": _encoded_body(
                                        "<html><head><style>.x{}</style></head>"
                                        "<body><p>Your offer &amp; next steps.</p>"
                                        "<script>ignore this</script></body></html>"
                                    )
                                },
                            }
                        ],
                    },
                    {
                        "mimeType": "text/plain",
                        "filename": "attachment.txt",
                        "body": {"data": _encoded_body("not email content")},
                    },
                ],
            },
        },
    )

    content = adapter.get_message_content("message-1")

    assert content.body_text == "Your offer & next steps."


def test_get_message_content_uses_the_declared_text_charset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    encoded_body = (
        base64.urlsafe_b64encode("Café".encode("iso-8859-1"))
        .decode("ascii")
        .rstrip("=")
    )
    adapter = _adapter(
        monkeypatch,
        message_response={
            "id": "message-1",
            "payload": {
                "mimeType": "text/plain",
                "headers": [
                    {
                        "name": "Content-Type",
                        "value": "text/plain; charset=iso-8859-1",
                    }
                ],
                "body": {"data": encoded_body},
            },
        },
    )

    content = adapter.get_message_content("message-1")

    assert content.body_text == "Café"


@pytest.mark.parametrize(
    "response",
    [
        {"id": "different-message", "payload": {"headers": []}},
        {"id": "message-1", "payload": "not-a-payload"},
        {
            "id": "message-1",
            "payload": {
                "mimeType": "text/plain",
                "headers": [],
                "body": {"data": "not base64"},
            },
        },
        {
            "id": "message-1",
            "payload": {
                "mimeType": "text/plain",
                "headers": [
                    {
                        "name": "Content-Type",
                        "value": "text/plain; charset=unknown-charset",
                    }
                ],
                "body": {"data": _encoded_body("content")},
            },
        },
    ],
)
def test_get_message_content_rejects_malformed_provider_data(
    monkeypatch: pytest.MonkeyPatch,
    response: object,
) -> None:
    adapter = _adapter(monkeypatch, message_response=response)

    with pytest.raises(
        GmailAPIError,
        match="gmail_message_content_invalid",
    ):
        adapter.get_message_content("message-1")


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
