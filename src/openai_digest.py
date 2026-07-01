"""OpenAI summarization and daily digest generation."""

from __future__ import annotations

import json
import os
from typing import Any

from openai import OpenAI

from src.gmail_client import EmailItem

USER_CONTEXT = (
    "I am transitioning from avionics systems engineering into AI safety, AI agents, "
    "evaluation, and high-reliability AI systems. I care about PhD preparation, "
    "FDE-style AI engineering, AI research taste, agent evaluation, and reliable AI "
    "tools for aviation/certification-like domains."
)

VALID_CATEGORIES = {
    "AI research",
    "AI safety",
    "agent engineering",
    "AI product",
    "AI governance",
    "research opportunity",
    "tooling",
    "event",
    "ignore",
}

VALID_ACTIONS = {"must_read", "skim", "save", "ignore"}


def _get_client() -> OpenAI:
    """Build an OpenAI client from environment configuration."""
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key or api_key == "replace_me":
        raise ValueError(
            "OPENAI_API_KEY is missing or still set to 'replace_me'. "
            "Copy .env.example to .env and set your key."
        )
    return OpenAI(api_key=api_key)


def _truncate_body(body: str, max_chars: int) -> str:
    """Limit email body length sent to the model for cost control."""
    if len(body) <= max_chars:
        return body
    return body[:max_chars] + "\n\n[truncated]"


def _parse_json_response(text: str) -> dict[str, Any]:
    """Parse model JSON output, tolerating fenced code blocks."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1]
        if cleaned.endswith("```"):
            cleaned = cleaned.rsplit("```", 1)[0]
    return json.loads(cleaned.strip())


def summarize_email(email: EmailItem) -> dict[str, Any]:
    """Summarize one email into structured JSON using the extractor model."""
    if not email.subject.strip() and not email.body.strip():
        raise ValueError("Skipping email with empty subject and empty body.")

    max_chars = int(os.getenv("MAX_EMAIL_BODY_CHARS", "12000"))
    model = os.getenv("EXTRACTOR_MODEL", "gpt-5.4-nano")
    client = _get_client()

    prompt = f"""
Summarize this email for a daily AI research digest.

Return ONLY valid JSON with these keys:
- title (string)
- source (string, sender or publication)
- one_sentence_summary (string)
- key_points (array of 2-5 short strings)
- relevance_to_user (integer 1-5)
- urgency (integer 1-5)
- category (one of: {", ".join(sorted(VALID_CATEGORIES))})
- why_it_matters (string)
- suggested_action (one of: must_read, skim, save, ignore)

User context:
{USER_CONTEXT}

Email metadata:
- sender: {email.sender}
- subject: {email.subject}
- date: {email.date}

Email body:
{_truncate_body(email.body, max_chars)}
""".strip()

    response = client.responses.create(
        model=model,
        input=prompt,
        text={"format": {"type": "json_object"}},
    )
    summary = _parse_json_response(response.output_text)
    summary.setdefault("title", email.subject or "Untitled")
    summary.setdefault("source", email.sender)
    summary["message_id"] = email.message_id
    summary["subject"] = email.subject
    summary["sender"] = email.sender
    return summary


def build_daily_digest(email_summaries: list[dict[str, Any]]) -> str:
    """Combine per-email summaries into one Markdown digest."""
    if not email_summaries:
        return (
            "# AI Research Digest\n\n"
            "No new emails were processed in this run.\n"
        )

    model = os.getenv("DIGEST_MODEL", "gpt-5.4-mini")
    client = _get_client()

    summaries_json = json.dumps(email_summaries, indent=2)
    prompt = f"""
Create a daily Markdown digest from these structured email summaries.

Personalize for this reader:
{USER_CONTEXT}

Use EXACTLY these section headings in this order:
# AI Research Digest
## Must Read
## Worth Skimming
## Opportunities / Deadlines
## Research Connections
## Ignore / Low Signal
## Suggested Next Actions

Rules:
- Place each email under the best section based on suggested_action and relevance.
- Use bullet points with title, source, one-line summary, and why it matters.
- Keep it concise and actionable.
- If a section has no items, write "None today."
- Do not invent emails not present in the input.

Input summaries JSON:
{summaries_json}
""".strip()

    response = client.responses.create(
        model=model,
        input=prompt,
    )
    return response.output_text.strip() + "\n"
