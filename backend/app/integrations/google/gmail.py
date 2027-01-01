import base64
import binascii
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from email.header import decode_header, make_header
from email.message import Message
from html.parser import HTMLParser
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
_MAX_MIME_NESTING = 20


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


@dataclass(frozen=True)
class GmailMessageContent:
    message_id: str
    sender: str | None
    subject: str | None
    body_text: str

    @property
    def classification_text(self) -> str:
        return json.dumps(
            {
                "sender": self.sender or "",
                "subject": self.subject or "",
                "body": self.body_text,
            },
            ensure_ascii=False,
        )


class _HTMLTextParser(HTMLParser):
    _BLOCK_TAGS = {
        "address",
        "article",
        "blockquote",
        "br",
        "dd",
        "div",
        "dl",
        "dt",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "hr",
        "li",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "td",
        "th",
        "tr",
        "ul",
    }
    _IGNORED_TAGS = {"head", "script", "style"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._ignored_tags: list[str] = []

    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        if self._ignored_tags:
            if tag in self._IGNORED_TAGS:
                self._ignored_tags.append(tag)
            return
        if tag in self._IGNORED_TAGS:
            self._ignored_tags.append(tag)
        else:
            self._parts.append("\n" if tag in self._BLOCK_TAGS else " ")

    def handle_endtag(self, tag: str) -> None:
        if self._ignored_tags:
            if tag == self._ignored_tags[-1]:
                self._ignored_tags.pop()
            return
        self._parts.append("\n" if tag in self._BLOCK_TAGS else " ")

    def handle_data(self, data: str) -> None:
        if not self._ignored_tags:
            self._parts.append(data)

    def get_text(self) -> str:
        return "\n".join(
            line.strip()
            for line in "".join(self._parts).splitlines()
            if line.strip()
        )


def _message_content_error() -> GmailAPIError:
    return GmailAPIError("gmail_message_content_invalid")


def _decode_header_value(value: str) -> str:
    try:
        return str(make_header(decode_header(value))).strip()
    except (LookupError, UnicodeDecodeError, ValueError) as error:
        raise _message_content_error() from error


def _read_headers(value: object) -> dict[str, str]:
    if not isinstance(value, list):
        raise _message_content_error()
    headers: dict[str, str] = {}
    for header in value:
        if not isinstance(header, Mapping):
            raise _message_content_error()
        name = header.get("name")
        header_value = header.get("value")
        if not isinstance(name, str) or not isinstance(header_value, str):
            raise _message_content_error()
        headers.setdefault(name.casefold(), _decode_header_value(header_value))
    return headers


def _decode_body_data(
    part: Mapping[str, Any],
    headers: Mapping[str, str],
) -> str:
    body = part.get("body", {})
    if not isinstance(body, Mapping):
        raise _message_content_error()
    encoded_data = body.get("data")
    if encoded_data is None:
        return ""
    if not isinstance(encoded_data, str):
        raise _message_content_error()

    try:
        padded_data = encoded_data + "=" * (-len(encoded_data) % 4)
        decoded_data = base64.b64decode(
            padded_data,
            altchars=b"-_",
            validate=True,
        )
    except (binascii.Error, ValueError) as error:
        raise _message_content_error() from error

    content_type = Message()
    header_value = headers.get("content-type")
    if header_value is not None:
        content_type["Content-Type"] = header_value
    charset = content_type.get_content_charset() or "utf-8"
    try:
        return decoded_data.decode(charset)
    except (LookupError, UnicodeDecodeError) as error:
        raise _message_content_error() from error


def _is_attachment(
    part: Mapping[str, Any],
    headers: Mapping[str, str],
) -> bool:
    filename = part.get("filename", "")
    if not isinstance(filename, str):
        raise _message_content_error()
    disposition = headers.get("content-disposition", "")
    return bool(filename.strip()) or disposition.casefold().startswith(
        "attachment"
    )


def _collect_text_parts(
    part: object,
    depth: int = 0,
) -> tuple[list[str], list[str]]:
    if depth > _MAX_MIME_NESTING or not isinstance(part, Mapping):
        raise _message_content_error()
    mime_type = part.get("mimeType")
    if not isinstance(mime_type, str):
        raise _message_content_error()

    headers = _read_headers(part.get("headers", []))
    if _is_attachment(part, headers):
        return [], []

    plain_text: list[str] = []
    html_text: list[str] = []
    normalized_mime_type = mime_type.casefold()
    if normalized_mime_type in {"text/plain", "text/html"}:
        text = _decode_body_data(part, headers).strip()
        if text:
            if normalized_mime_type == "text/plain":
                plain_text.append(text)
            else:
                parser = _HTMLTextParser()
                parser.feed(text)
                parser.close()
                parsed_text = parser.get_text()
                if parsed_text:
                    html_text.append(parsed_text)

    parts = part.get("parts", [])
    if not isinstance(parts, list):
        raise _message_content_error()
    for nested_part in parts:
        nested_plain, nested_html = _collect_text_parts(
            nested_part,
            depth + 1,
        )
        plain_text.extend(nested_plain)
        html_text.extend(nested_html)
    return plain_text, html_text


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
        self._service: Any | None = None

    def _execute(self, operation: Callable[[Any], object]) -> object:
        try:
            if self._service is None:
                self._service = build(
                    "gmail",
                    "v1",
                    credentials=self._credentials,
                    cache_discovery=False,
                )
            return operation(self._service)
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

    def get_message_content(self, message_id: str) -> GmailMessageContent:
        if not isinstance(message_id, str) or not message_id:
            raise GmailAPIError("gmail_message_id_invalid")
        response = self._execute(
            lambda service: service.users()
            .messages()
            .get(
                userId="me",
                id=message_id,
                format="full",
                fields="id,payload",
            )
            .execute()
        )
        if not isinstance(response, Mapping):
            raise _message_content_error()
        returned_id = response.get("id")
        payload = response.get("payload")
        if (
            not isinstance(returned_id, str)
            or returned_id != message_id
            or not isinstance(payload, Mapping)
        ):
            raise _message_content_error()

        headers = _read_headers(payload.get("headers", []))
        plain_text, html_text = _collect_text_parts(payload)
        body_text = "\n\n".join(plain_text or html_text)
        return GmailMessageContent(
            message_id=returned_id,
            sender=headers.get("from"),
            subject=headers.get("subject"),
            body_text=body_text,
        )
