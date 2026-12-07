"""Lightweight HTML scraper and shared normalization helpers."""

from __future__ import annotations

import calendar
from datetime import date, datetime, timezone
import html
import re
from urllib.parse import urljoin
import warnings

from bs4 import BeautifulSoup, MarkupResemblesLocatorWarning
from dateutil import parser as date_parser
import httpx

from cfp_watcher.models import Opportunity, Source, VALID_MODALITIES


warnings.filterwarnings("ignore", category=MarkupResemblesLocatorWarning)

# Require an explicit year or month name before invoking dateutil to avoid false matches on plain numbers.
_DATE_CANDIDATE_RE = re.compile(
    r"\b(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}"
    r"|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?"
    r"|\d{1,2}(?:st|nd|rd|th)?\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?(?:,?\s+\d{4})?)\b",
    re.IGNORECASE,
)
_EXPLICIT_YEAR_RE = re.compile(r"\b(20\d{2})\b")
_MONTH_YEAR_RE = re.compile(
    r"\b((?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+20\d{2})\b",
    re.IGNORECASE,
)
_EPOCH_RE = re.compile(r"^\d{10,13}(?:\.\d+)?$")
_DEADLINE_HINT_RE = re.compile(
    r"(?:deadline|due|closes?|until|apply by|submission[s]?)\s*[:\-–]?\s*([^\n.;|]{4,45})",
    re.IGNORECASE,
)


def clean_text(raw: str | None, max_len: int = 400) -> str:
    """Strip HTML markup, collapse whitespace, and truncate long descriptions."""
    if not raw:
        return ""
    stripped = raw.strip()
    if stripped.startswith(("http://", "https://")) or "<" not in stripped:
        text = html.unescape(stripped)
    else:
        text = BeautifulSoup(stripped, "html.parser").get_text(" ", strip=True)
    normalized = " ".join(text.split())
    if len(normalized) <= max_len:
        return normalized
    return normalized[: max_len - 3].rstrip() + "..."


def extract_explicit_year_dates(text: str) -> list[date]:
    """Extract calendar dates that include an explicit 4-digit year."""
    dates: list[date] = []
    for match in _DATE_CANDIDATE_RE.finditer(text):
        candidate = match.group(0)
        if not _EXPLICIT_YEAR_RE.search(candidate):
            continue
        try:
            dates.append(date_parser.parse(candidate, fuzzy=True).date())
        except (ValueError, OverflowError):
            continue

    if not dates:
        for match in _MONTH_YEAR_RE.finditer(text):
            try:
                parsed = date_parser.parse(match.group(1), default=datetime(2000, 1, 1)).date()
                last_day = calendar.monthrange(parsed.year, parsed.month)[1]
                dates.append(date(parsed.year, parsed.month, last_day))
            except (ValueError, OverflowError):
                continue
    return dates


def parse_deadline(raw: str | int | float | None) -> date | None:
    """Parse a date string or Unix timestamp into a date object."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        ts = float(raw)
        if ts >= 1e11:
            ts /= 1000.0
        try:
            return datetime.fromtimestamp(ts, tz=timezone.utc).date()
        except (ValueError, OSError, OverflowError):
            return None

    text = raw.strip()
    if _EPOCH_RE.fullmatch(text):
        return parse_deadline(float(text))

    match = _DATE_CANDIDATE_RE.search(text)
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
