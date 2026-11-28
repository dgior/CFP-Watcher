"""Source collection dispatcher supporting RSS/Atom, HTML, and JSON endpoints."""

from __future__ import annotations

import logging
from urllib.parse import urljoin

import httpx

from cfp_watcher.collectors.html import (
    clean_text,
    extract_deadline_from_text,
    fetch_html,
    infer_modality,
    parse_deadline,
)
from cfp_watcher.collectors.rss import fetch_rss
from cfp_watcher.models import Opportunity, Source


logger = logging.getLogger(__name__)


def _resolve_path(obj: object, dotted_path: str | None) -> object:
    if not dotted_path:
        return obj
    current = obj
    for part in dotted_path.split("."):
        if isinstance(current, dict):
            current = current.get(part)
        else:
            return None
    return current


def fetch_json(source: Source, client: httpx.Client) -> list[Opportunity]:
    """Fetch a public JSON endpoint and map records using configured field paths."""
    response = client.get(source.url)
    response.raise_for_status()

    payload = response.json()
    items = _resolve_path(payload, source.items_path)
    if not isinstance(items, list):
        raise ValueError(f"Expected JSON list at path '{source.items_path or '<root>'}' for {source.name}")

    sel = source.selectors
    opportunities: list[Opportunity] = []

    for item in items:
        if not isinstance(item, dict):
            continue
        raw_title = _resolve_path(item, sel.get("title", "title"))
        title = clean_text(str(raw_title) if raw_title is not None else "", 220)
        if not title:
            continue

        raw_link = _resolve_path(item, sel.get("link", "url"))
        link = urljoin(source.url, str(raw_link).strip()) if raw_link else source.url

        raw_org = _resolve_path(item, sel.get("organization", "organization"))
        organization = (
            clean_text(str(raw_org), 120)
            if raw_org
            else (source.organization or source.name)
        )

        raw_summary = _resolve_path(item, sel.get("summary", "summary"))
        summary = clean_text(str(raw_summary) if raw_summary is not None else "")

        raw_deadline = _resolve_path(item, sel.get("deadline", "deadline"))
        deadline = (
            parse_deadline(str(raw_deadline))
            if raw_deadline is not None
            else extract_deadline_from_text(f"{title} {summary}")
        )

        raw_modality = _resolve_path(item, sel.get("modality", "modality"))
        modality_text = f"{raw_modality or ''} {title} {summary}"
        modality = infer_modality(modality_text, source.default_modality)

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


def collect_source(source: Source, client: httpx.Client) -> list[Opportunity]:
    """Collect opportunities from a single configured source."""
    if source.type == "rss":
        return fetch_rss(source, client)
    if source.type == "html":
        return fetch_html(source, client)
    if source.type == "json":
        return fetch_json(source, client)
    raise ValueError(f"Unsupported source type: {source.type}")


def collect_all(sources: list[Source], timeout: float = 15.0) -> list[Opportunity]:
    """Poll all enabled sources, isolating network or parsing errors per source."""
    results: list[Opportunity] = []
    headers = {"User-Agent": "cfp-watcher/0.1 (+https://github.com/cfp-watcher)"}

    with httpx.Client(timeout=timeout, follow_redirects=True, headers=headers) as client:
        for source in sources:
            if not source.enabled:
                logger.debug("Skipping disabled source: %s", source.name)
                continue
            try:
                items = collect_source(source, client)
                logger.info("Collected %d item(s) from %s", len(items), source.name)
                results.extend(items)
            except httpx.HTTPError as exc:
                logger.warning("Network/HTTP error on source '%s': %s", source.name, exc)
            except Exception as exc:
                logger.warning("Failed to parse source '%s': %s", source.name, exc)

    return results
