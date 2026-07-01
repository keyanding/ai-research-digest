"""Write daily Markdown digests to disk."""

from __future__ import annotations

from datetime import date
from pathlib import Path

DIGEST_DIR = Path("data/digests")


def save_digest(markdown: str, digest_dir: Path = DIGEST_DIR) -> Path:
    """Save digest Markdown and return the output file path."""
    digest_dir.mkdir(parents=True, exist_ok=True)
    today = date.today().isoformat()
    output_path = digest_dir / f"{today}-ai-research-digest.md"
    output_path.write_text(markdown, encoding="utf-8")
    return output_path
