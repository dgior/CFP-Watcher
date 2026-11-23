"""Domain models for monitored sources and normalized opportunities."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
import hashlib
from urllib.parse import urlparse, urlunparse


VALID_SOURCE_TYPES = frozenset({"rss", "html", "json"})
VALID_MODALITIES = frozenset({"remote", "hybrid", "in-person", "unknown"})


def normalize_url(raw_url: str) -> str:
    """Strip whitespace, fragments, and trailing slashes for stable hashing."""
    parsed = urlparse(raw_url.strip())
    clean_path = parsed.path.rstrip("/") or "/"
    return urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), clean_path, "", parsed.query, ""))


def compute_uid(url: str, title: str) -> str:
    """Generate a deterministic 24-char SHA-256 hex digest from URL and title."""
    norm_url = normalize_url(url)
    norm_title = " ".join(title.lower().split())
    payload = f"{norm_url}|{norm_title}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:24]


@dataclass(slots=True)
class Source:
    """Configured feed, HTML page, or JSON endpoint to poll."""

    name: str
    type: str
    url: str
    category: str = "general"
    organization: str | None = None
    default_modality: str = "unknown"
    enabled: bool = True
    selectors: dict[str, str] = field(default_factory=dict)
    items_path: str | None = None


@dataclass(slots=True)
class Opportunity:
    """Normalized call for papers, grant, or research fellowship."""

    title: str
    url: str
    source: str
    organization: str = "Unknown"
    deadline: date | None = None
    modality: str = "unknown"
    summary: str = ""
    category: str = "general"
    uid: str = ""
    score: int = 0
    llm_reason: str | None = None

    def __post_init__(self) -> None:
        self.title = " ".join(self.title.split())
        self.url = self.url.strip()
        self.organization = " ".join(self.organization.split()) or "Unknown"
        self.modality = self.modality.lower().strip()
        if self.modality not in VALID_MODALITIES:
            self.modality = "unknown"
        if not self.uid:
            self.uid = compute_uid(self.url, self.title)


@dataclass(slots=True)
class FilterConfig:
    """Deterministic filtering rules and relevance threshold."""

    include_keywords: list[str] = field(default_factory=list)
    exclude_keywords: list[str] = field(default_factory=list)
    allowed_modalities: list[str] = field(default_factory=list)
    min_score: int = 2
    allow_missing_deadline: bool = True
    max_days_until_deadline: int | None = None
