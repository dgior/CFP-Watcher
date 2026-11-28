"""Lightweight HTML scraper and shared normalization helpers."""

from __future__ import annotations

from datetime import date
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from dateutil import parser as date_parser
import httpx

from cfp_watcher.models import Opportunity, Source, VALID_MODALITIES


# Require an explicit year or month name before invoking dateutil to avoid false matches on plain numbers.
_DATE_CANDIDATE_RE = re.compile(
    r"\b(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}"
    r"|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?"
    r"|\d{1,2}(?:st|nd|rd|th)?\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?(?:,?\s+\d{4})?)\b",
    re.IGNORECASE,
)
_DEADLINE_HINT_RE = re.compile(
    r"(?:deadline|due|closes?|until|apply by|submission[s]?)\s*[:\-–]?\s*([^\n.;|]{4,45})",
    re.IGNORECASE,
)


def clean_text(raw: str | None, max_len: int = 400) -> str:
    """Strip HTML markup, collapse whitespace, and truncate long descriptions."""
    if not raw:
        return ""
    text = BeautifulSoup(raw, "html.parser").get_text(" ", strip=True)
    normalized = " ".join(text.split())
    if len(normalized) <= max_len:
        return normalized
    return normalized[: max_len - 3].rstrip() + "..."


def parse_deadline(raw: str | None) -> date | None:
    """Parse a date string into a date object when a clear calendar date is present."""
    if not raw:
        return None
    match = _DATE_CANDIDATE_RE.search(raw)
    if not match:
        return None
    try:
        parsed = date_parser.parse(match.group(0), fuzzy=True)
        return parsed.date()
    except (ValueError, OverflowError):
        return None


def extract_deadline_from_text(text: str) -> date | None:
    """Look for a labeled deadline phrase inside free-form description text."""
    hint = _DEADLINE_HINT_RE.search(text)
    if hint:
        parsed = parse_deadline(hint.group(1))
        if parsed is not None:
            return parsed
    return None


def infer_modality(text: str, default: str = "unknown") -> str:
    """Infer attendance modality from text keywords, falling back to source default."""
    lowered = text.lower()
    if "hybrid" in lowered:
        return "hybrid"
    if any(token in lowered for token in ("remote", "online", "virtual")):
        return "remote"
    if any(token in lowered for token in ("in-person", "in person", "on-site", "onsite")):
        return "in-person"
    return default if default in VALID_MODALITIES else "unknown"


def _extract_first(node: BeautifulSoup, selector: str | None) -> BeautifulSoup | None:
    if not selector:
        return None
    return node.select_one(selector)


def fetch_html(source: Source, client: httpx.Client) -> list[Opportunity]:
    """Fetch a static or semi-structured HTML page and extract opportunities via CSS selectors."""
    response = client.get(source.url)
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")
    item_selector = source.selectors.get("item", "article")
    nodes = soup.select(item_selector)

    opportunities: list[Opportunity] = []
    for node in nodes:
        title_node = _extract_first(node, source.selectors.get("title", "h2, h3, a"))
        title = clean_text(title_node.get_text(" ", strip=True) if title_node else node.get_text(" ", strip=True), 220)
        if not title:
            continue

        link_node = _extract_first(node, source.selectors.get("link", "a"))
        href = link_node.get("href") if link_node else None
        if not href and title_node and title_node.name == "a":
            href = title_node.get("href")
        url = urljoin(source.url, str(href)) if href else source.url

        org_node = _extract_first(node, source.selectors.get("organization"))
        organization = clean_text(org_node.get_text(" ", strip=True), 120) if org_node else (source.organization or source.name)

        summary_node = _extract_first(node, source.selectors.get("summary", "p"))
        summary = clean_text(summary_node.get_text(" ", strip=True) if summary_node else "")

        deadline_node = _extract_first(node, source.selectors.get("deadline"))
        deadline_raw = deadline_node.get_text(" ", strip=True) if deadline_node else ""
        deadline = parse_deadline(deadline_raw) or extract_deadline_from_text(f"{title} {summary}")

        modality = infer_modality(f"{title} {summary}", source.default_modality)

        opportunities.append(
            Opportunity(
                title=title,
                url=url,
                source=source.name,
                organization=organization,
                deadline=deadline,
                modality=modality,
                summary=summary,
                category=source.category,
            )
        )
    return opportunities
