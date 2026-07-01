"""CLI entry point for the AI Research Digest pipeline."""

from __future__ import annotations

import os
import sys

from dotenv import load_dotenv

# Load .env and apply proxy settings before any network-related imports.
load_dotenv()


def _apply_proxy_env() -> None:
    """Copy HTTP(S)_PROXY from .env into os.environ for downstream HTTP clients."""
    for key in ("HTTP_PROXY", "HTTPS_PROXY"):
        value = os.getenv(key, "").strip()
        if not value:
            continue
        if value.startswith("https://127.0.0.1") or value.startswith("https://localhost"):
            value = "http://" + value[len("https://") :]
        os.environ[key] = value
        os.environ[key.lower()] = value


_apply_proxy_env()

import argparse
import logging

from src.gmail_client import get_gmail_service, get_label_id, fetch_email, list_recent_message_ids
from src.markdown_writer import save_digest
from src.openai_digest import build_daily_digest, summarize_email
from src.storage import has_seen, init_db, mark_seen


def _configure_logging() -> None:
    """Configure readable terminal logs for the CLI."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
        datefmt="%H:%M:%S",
    )


def _proxy_status() -> str:
    """Return a log-safe summary of whether a proxy is configured."""
    proxy = (
        os.getenv("HTTPS_PROXY")
        or os.getenv("https_proxy")
        or os.getenv("HTTP_PROXY")
        or os.getenv("http_proxy")
        or ""
    ).strip()
    return proxy if proxy else "none"


def _parse_args() -> argparse.Namespace:
    """Parse CLI flags for digest runs."""
    parser = argparse.ArgumentParser(
        description="Summarize Gmail AI/Research label emails into a daily Markdown digest.",
    )
    parser.add_argument(
        "--max-emails",
        type=int,
        default=None,
        help="Maximum emails to fetch (default from MAX_EMAILS_PER_RUN in .env).",
    )
    parser.add_argument(
        "--query",
        type=str,
        default=None,
        help="Gmail search query (default from GMAIL_QUERY in .env).",
    )
    parser.add_argument(
        "--ignore-seen",
        action="store_true",
        help="Process messages even if already recorded in SQLite.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch emails and print metadata only; skip OpenAI and digest save.",
    )
    return parser.parse_args()


def main() -> int:
    """Run the end-to-end digest workflow."""
    _configure_logging()
    args = _parse_args()
    logger = logging.getLogger(__name__)

    label_name = os.getenv("GMAIL_LABEL_NAME", "3.1: AI / Research")
    query = args.query or os.getenv("GMAIL_QUERY", "newer_than:1d")
    max_emails = args.max_emails or int(os.getenv("MAX_EMAILS_PER_RUN", "20"))

    logger.info("Initializing SQLite storage")
    init_db()

    logger.info(
        "Connecting to Gmail (timeout=%ss, retries=%s, proxy=%s)",
        os.getenv("GMAIL_HTTP_TIMEOUT_SECONDS", "120"),
        os.getenv("GMAIL_HTTP_RETRIES", "5"),
        _proxy_status(),
    )
    try:
        service = get_gmail_service()
    except FileNotFoundError as exc:
        logger.error(str(exc))
        return 1

    try:
        label_id = get_label_id(service, label_name)
    except ValueError as exc:
        logger.error(str(exc))
        return 1
    except (TimeoutError, OSError, ConnectionError) as exc:
        logger.error(
            "Gmail API network error while resolving label: %s. "
            "If you use a VPN, set HTTP_PROXY/HTTPS_PROXY in .env (e.g. Clash on "
            "http://127.0.0.1:1080), increase GMAIL_HTTP_TIMEOUT_SECONDS, or use "
            "split tunneling for googleapis.com.",
            exc,
        )
        return 1

    logger.info("Resolved label %r -> %s", label_name, label_id)
    logger.info("Fetching up to %s messages with query %r", max_emails, query)

    try:
        message_ids = list_recent_message_ids(
            service,
            label_id=label_id,
            query=query,
            max_results=max_emails,
        )
    except (TimeoutError, OSError, ConnectionError) as exc:
        logger.error(
            "Gmail API network error while listing messages: %s. "
            "Check HTTP_PROXY/HTTPS_PROXY in .env or VPN routing for googleapis.com.",
            exc,
        )
        return 1
    logger.info("Found %s candidate message(s)", len(message_ids))

    summaries = []
    processed = 0
    skipped_seen = 0

    for message_id in message_ids:
        if not args.ignore_seen and has_seen(message_id):
            skipped_seen += 1
            logger.info("Skipping already-seen message %s", message_id)
            continue

        try:
            email = fetch_email(service, message_id)
        except (TimeoutError, OSError, ConnectionError) as exc:
            logger.error(
                "Gmail API network error while fetching %s: %s",
                message_id,
                exc,
            )
            continue

        if args.dry_run:
            logger.info("[dry-run] %s | %s", email.sender, email.subject or "(no subject)")
            processed += 1
            continue

        if not email.subject.strip() and not email.body.strip():
            logger.info("Skipping empty email %s", message_id)
            continue

        try:
            summary = summarize_email(email)
        except ValueError as exc:
            logger.info(str(exc))
            continue
        except Exception as exc:
            logger.error("OpenAI summarization failed for %s: %s", message_id, exc)
            continue

        mark_seen(message_id, email.subject, email.sender)
        summaries.append(summary)
        processed += 1
        logger.info(
            "Summarized: %s | action=%s | category=%s",
            email.subject or "(no subject)",
            summary.get("suggested_action"),
            summary.get("category"),
        )

    if args.dry_run:
        logger.info(
            "Dry run complete. Processed %s message(s), skipped %s seen.",
            processed,
            skipped_seen,
        )
        return 0

    logger.info("Building daily digest from %s summary(ies)", len(summaries))
    try:
        digest_markdown = build_daily_digest(summaries)
    except Exception as exc:
        logger.error("Digest generation failed: %s", exc)
        return 1

    output_path = save_digest(digest_markdown)
    logger.info("Digest saved to %s", output_path.resolve())
    logger.info(
        "Run complete. Summarized %s new message(s), skipped %s seen.",
        len(summaries),
        skipped_seen,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
