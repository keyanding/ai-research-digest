"""Tests for Gmail body extraction helpers."""

from src.gmail_client import (
    decode_base64url,
    extract_body_from_payload,
    strip_html,
)


def test_decode_base64url():
    """Gmail base64url payloads decode to the original UTF-8 text."""
    encoded = "SGVsbG8sIHdvcmxkIQ"
    assert decode_base64url(encoded) == "Hello, world!"


def test_strip_html():
    """Simple HTML tags are removed and whitespace is normalized."""
    html = "<p>Hello <strong>world</strong></p>"
    assert strip_html(html) == "Hello world"


def test_plain_text_extraction():
    """Single-part text/plain payloads return decoded body text."""
    payload = {
        "mimeType": "text/plain",
        "body": {"data": "SGVsbG8gZnJvbSBwbGFpbg=="},
    }
    assert extract_body_from_payload(payload) == "Hello from plain"


def test_nested_multipart_extraction():
    """Nested multipart messages prefer plain text over HTML."""
    payload = {
        "mimeType": "multipart/alternative",
        "parts": [
            {
                "mimeType": "text/plain",
                "body": {"data": "UGxhaW4gdGV4dA=="},
            },
            {
                "mimeType": "text/html",
                "body": {"data": "PGI+aHRtbCB0ZXh0PC9iPg=="},
            },
        ],
    }
    assert extract_body_from_payload(payload) == "Plain text"


def test_nested_multipart_html_fallback():
    """HTML-only nested parts are stripped when plain text is absent."""
    payload = {
        "mimeType": "multipart/alternative",
        "parts": [
            {
                "mimeType": "text/html",
                "body": {"data": "PGI+aHRtbCBvbmx5PC9iPg=="},
            },
        ],
    }
    assert extract_body_from_payload(payload) == "html only"
