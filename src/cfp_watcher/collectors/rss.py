"""RSS and Atom feed collector."""

from __future__ import annotations

import feedparser
import httpx

from cfp_watcher.collectors.html import (
    clean_text,
    extract_deadline_from_text,
    infer_modality,
    parse_deadline,
)
from cfp_watcher.models import Opportunity, Source


def fetch_rss(source: Source, client: httpx.Client) -> list[Opportunity]:
    """Fetch an RSS/Atom feed and normalize entries into Opportunity records."""
    response = client.get(source.url)
    response.raise_for_status()

    parsed = feedparser.parse(response.content)
    if parsed.bozo and not parsed.entries:
        raise ValueError(f"Malformed feed from {source.url}: {parsed.bozo_exception}")

    feed_title = clean_text(getattr(parsed.feed, "title", None), 120)
    opportunities: list[Opportunity] = []

    for entry in parsed.entries:
        title = clean_text(entry.get("title"), 220)
        link = str(entry.get("link") or "").strip()
        if not title or not link:
            continue

        raw_summary = entry.get("summary") or entry.get("description") or ""
        if not raw_summary and entry.get("content"):
            raw_summary = entry["content"][0].get("value", "")
        summary = clean_text(raw_summary)

        organization = (
            clean_text(entry.get("author"), 120)
            or source.organization
            or feed_title
            or source.name
        )

        # Prefer explicit deadline cues in the text; feed published dates reflect posting time, not CFP deadlines.
        deadline = extract_deadline_from_text(f"{title} {summary}")
        if deadline is None and entry.get("deadline"):
            deadline = parse_deadline(str(entry.get("deadline")))

        modality = infer_modality(f"{title} {summary}", source.default_modality)

        opportunities.append(
            Opportunity(
                title=title,
                url=link,
                source=source.name,
                organization=organization,
                deadline=deadline,
                modality=modality,
                summary=summary,
                category=source.category,
            )
        )
    return opportunities
