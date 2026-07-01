"""Gmail OAuth client and email body extraction."""

from __future__ import annotations

import base64
import logging
import os
import re
import time
from dataclasses import dataclass
from email.utils import parseaddr
from html import unescape
from pathlib import Path

import httplib2
from google.auth.transport.requests import AuthorizedSession, Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

logger = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
CREDENTIALS_PATH = Path("credentials.json")
TOKEN_PATH = Path("token.json")

HTML_TAG_RE = re.compile(r"<[^>]+>")
WHITESPACE_RE = re.compile(r"\s+")


@dataclass
class EmailItem:
    """Normalized Gmail message fields used for summarization."""

    message_id: str
    thread_id: str
    sender: str
    subject: str
    date: str
    snippet: str
    body: str


def decode_base64url(data: str) -> str:
    """Decode Gmail's URL-safe base64 payload into UTF-8 text."""
    if not data:
        return ""
    padding = "=" * (-len(data) % 4)
    raw = base64.urlsafe_b64decode(data + padding)
    return raw.decode("utf-8", errors="replace")


def strip_html(html: str) -> str:
    """Remove simple HTML tags and collapse whitespace."""
    if not html:
        return ""
    text = HTML_TAG_RE.sub(" ", html)
    text = unescape(text)
    text = WHITESPACE_RE.sub(" ", text)
    return text.strip()


def _extract_body_from_payload(payload: dict) -> str:
    """Recursively extract plain text from Gmail message payload parts."""
    mime_type = payload.get("mimeType", "")
    body_data = payload.get("body", {}).get("data")

    if mime_type == "text/plain" and body_data:
        return decode_base64url(body_data)
    if mime_type == "text/html" and body_data:
        return strip_html(decode_base64url(body_data))

    parts = payload.get("parts") or []
    plain_chunks: list[str] = []
    html_chunks: list[str] = []

    for part in parts:
        part_mime = part.get("mimeType", "")
        if part_mime.startswith("multipart/"):
            nested = _extract_body_from_payload(part)
            if nested:
                plain_chunks.append(nested)
            continue

        part_body = part.get("body", {}).get("data")
        if not part_body:
            continue

        decoded = decode_base64url(part_body)
        if part_mime == "text/plain":
            plain_chunks.append(decoded)
        elif part_mime == "text/html":
            html_chunks.append(strip_html(decoded))

    if plain_chunks:
        return "\n".join(chunk.strip() for chunk in plain_chunks if chunk.strip())
    if html_chunks:
        return "\n".join(chunk.strip() for chunk in html_chunks if chunk.strip())
    return ""


def extract_body_from_payload(payload: dict) -> str:
    """Public wrapper for payload body extraction (used by tests and fetch)."""
    return _extract_body_from_payload(payload)


def _get_http_timeout_seconds() -> int:
    """Return Gmail HTTP timeout; VPN users often need 120+ seconds."""
    return int(os.getenv("GMAIL_HTTP_TIMEOUT_SECONDS", "120"))


def _get_http_retries() -> int:
    """Return how many times to retry transient Gmail network failures."""
    return int(os.getenv("GMAIL_HTTP_RETRIES", "5"))


class _TimeoutRequest(Request):
    """OAuth token refresh request with timeout and optional proxy support."""

    def __init__(self, timeout_seconds: int, proxies: dict[str, str] | None = None):
        import requests

        session = requests.Session()
        if proxies:
            session.proxies.update(proxies)
        super().__init__(session=session)
        self.timeout_seconds = timeout_seconds

    def __call__(
        self,
        url,
        method="GET",
        body=None,
        headers=None,
        timeout=None,
        **kwargs,
    ):
        if timeout is None:
            timeout = self.timeout_seconds
        return super().__call__(
            url,
            method=method,
            body=body,
            headers=headers,
            timeout=timeout,
            **kwargs,
        )


def _normalize_proxy_url(proxy_url: str) -> str:
    """Normalize local HTTP proxy URLs (use http:// scheme for CONNECT proxies)."""
    proxy_url = proxy_url.strip()
    if proxy_url.startswith("https://127.0.0.1") or proxy_url.startswith("https://localhost"):
        return "http://" + proxy_url[len("https://") :]
    return proxy_url


def _proxy_url_from_env() -> str:
    """Return the configured proxy URL from environment variables."""
    return (
        os.getenv("HTTPS_PROXY")
        or os.getenv("https_proxy")
        or os.getenv("HTTP_PROXY")
        or os.getenv("http_proxy")
        or ""
    ).strip()


def _proxies_from_env() -> dict[str, str] | None:
    """Build a requests-compatible proxies dict from environment variables."""
    proxy_url = _normalize_proxy_url(_proxy_url_from_env())
    if not proxy_url:
        return None
    return {"http": proxy_url, "https": proxy_url}


class _RequestsAuthorizedHttp:
    """httplib2-compatible transport backed by requests (works with HTTP proxies)."""

    def __init__(self, creds: Credentials, timeout_seconds: int):
        self._session = AuthorizedSession(creds)
        proxies = _proxies_from_env()
        if proxies:
            self._session.proxies.update(proxies)
        self._timeout = timeout_seconds

    def request(
        self,
        uri,
        method="GET",
        body=None,
        headers=None,
        redirections=httplib2.DEFAULT_MAX_REDIRECTS,
        connection_type=None,
    ):
        response = self._session.request(
            method,
            uri,
            data=body,
            headers=headers,
            timeout=self._timeout,
        )

        class _Response:
            status = response.status_code
            reason = response.reason

            def get(self, name, default=None):
                return response.headers.get(name, default)

            def __contains__(self, name):
                return name in response.headers

        return _Response(), response.content

    def close(self) -> None:
        self._session.close()


def _build_authorized_http(creds: Credentials, timeout_seconds: int) -> _RequestsAuthorizedHttp:
    """Build an OAuth-aware HTTP client with timeout and proxy support."""
    return _RequestsAuthorizedHttp(creds, timeout_seconds)


def _proxy_info_from_env() -> httplib2.ProxyInfo | None:
    """Legacy helper retained for tests; prefer _proxies_from_env for API calls."""
    proxy_url = _normalize_proxy_url(_proxy_url_from_env())
    if not proxy_url:
        return None
    return httplib2.proxy_info_from_url(proxy_url)


def _execute_with_retry(request, retries: int | None = None):
    """Execute a Gmail API request with retries for slow or flaky network paths."""
    max_attempts = retries if retries is not None else _get_http_retries()
    last_error: Exception | None = None

    for attempt in range(1, max_attempts + 1):
        try:
            return request.execute()
        except (TimeoutError, OSError, ConnectionError) as exc:
            last_error = exc
            if attempt >= max_attempts:
                break
            delay = min(2 ** attempt, 30)
            logger.warning(
                "Gmail API network error (attempt %s/%s): %s. Retrying in %ss...",
                attempt,
                max_attempts,
                exc,
                delay,
            )
            time.sleep(delay)
        except HttpError as exc:
            if exc.resp.status in {429, 500, 502, 503, 504} and attempt < max_attempts:
                delay = min(2 ** attempt, 30)
                logger.warning(
                    "Gmail API HTTP %s (attempt %s/%s). Retrying in %ss...",
                    exc.resp.status,
                    attempt,
                    max_attempts,
                    delay,
                )
                time.sleep(delay)
                last_error = exc
                continue
            raise

    assert last_error is not None
    raise last_error


def get_gmail_service(
    credentials_path: Path = CREDENTIALS_PATH,
    token_path: Path = TOKEN_PATH,
):
    """Authenticate with Gmail OAuth and return an API service client."""
    timeout_seconds = _get_http_timeout_seconds()
    creds = None
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(_TimeoutRequest(timeout_seconds, _proxies_from_env()))
        else:
            if not credentials_path.exists():
                raise FileNotFoundError(
                    f"Missing {credentials_path}. Place your Google OAuth "
                    "client credentials JSON in the project root."
                )
            flow = InstalledAppFlow.from_client_secrets_file(
                str(credentials_path),
                SCOPES,
            )
            creds = flow.run_local_server(port=0)

        token_path.write_text(creds.to_json(), encoding="utf-8")

    authorized_http = _build_authorized_http(creds, timeout_seconds)
    return build("gmail", "v1", http=authorized_http, cache_discovery=False)


def get_label_id(service, label_name: str) -> str:
    """Resolve a human-readable Gmail label name to its API label ID."""
    request = service.users().labels().list(userId="me")
    response = _execute_with_retry(request)
    labels = response.get("labels", [])

    for label in labels:
        if label.get("name") == label_name:
            return label["id"]

    available = sorted(label.get("name", "") for label in labels)
    raise ValueError(
        f"Gmail label not found: {label_name!r}\n"
        "Available labels:\n"
        + "\n".join(f"  - {name}" for name in available)
    )


def list_recent_message_ids(
    service,
    label_id: str,
    query: str,
    max_results: int,
) -> list[str]:
    """List Gmail message IDs for a label, filtered by query and capped."""
    request = service.users().messages().list(
        userId="me",
        labelIds=[label_id],
        q=query,
        maxResults=max_results,
    )
    response = _execute_with_retry(request)
    messages = response.get("messages", [])
    return [message["id"] for message in messages]


def _header_value(headers: list[dict], name: str) -> str:
    """Return the first matching RFC822 header value."""
    for header in headers:
        if header.get("name", "").lower() == name.lower():
            return header.get("value", "")
    return ""


def fetch_email(service, message_id: str) -> EmailItem:
    """Fetch and normalize a single Gmail message."""
    request = service.users().messages().get(
        userId="me",
        id=message_id,
        format="full",
    )
    message = _execute_with_retry(request)

    payload = message.get("payload", {})
    headers = payload.get("headers", [])
    sender_raw = _header_value(headers, "From")
    sender = parseaddr(sender_raw)[1] or sender_raw or "unknown"
    subject = _header_value(headers, "Subject") or ""
    date = _header_value(headers, "Date") or ""
    snippet = message.get("snippet", "") or ""
    body = extract_body_from_payload(payload).strip()

    if not body and snippet:
        body = snippet

    return EmailItem(
        message_id=message_id,
        thread_id=message.get("threadId", ""),
        sender=sender,
        subject=subject,
        date=date,
        snippet=snippet,
        body=body,
    )
