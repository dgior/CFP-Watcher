from __future__ import annotations

from datetime import date
import warnings

from bs4 import MarkupResemblesLocatorWarning
import httpx
import pytest

from cfp_watcher.collectors.html import clean_text
from cfp_watcher.filter import evaluate_deterministic, filter_opportunities
from cfp_watcher.models import FilterConfig, Opportunity


TODAY = date(2026, 5, 1)


def _rules(**overrides: object) -> FilterConfig:
    defaults: dict[str, object] = {
        "include_keywords": ["distributed systems", "consensus", "grant", "fellowship"],
        "exclude_keywords": ["blockchain", "marketing"],
        "allowed_modalities": ["remote", "hybrid"],
        "min_score": 2,
        "allow_missing_deadline": True,
        "max_days_until_deadline": 90,
    }
    defaults.update(overrides)
    return FilterConfig(**defaults)  # type: ignore[arg-type]


def test_rejects_expired_and_too_distant_deadlines() -> None:
    rules = _rules()
    expired = Opportunity(
        title="Distributed Systems Grant",
        url="https://example.org/1",
        source="test",
        deadline=date(2026, 4, 20),
        modality="remote",
    )
    too_far = Opportunity(
        title="Distributed Systems Grant",
        url="https://example.org/2",
        source="test",
        deadline=date(2026, 10, 15),
        modality="remote",
    )
    assert evaluate_deterministic(expired, rules, today=TODAY) == (False, 0)
    assert evaluate_deterministic(too_far, rules, today=TODAY) == (False, 0)


def test_rejects_missing_deadline_when_disallowed() -> None:
    rules = _rules(allow_missing_deadline=False)
    opp = Opportunity(
        title="Distributed Systems Fellowship",
        url="https://example.org/3",
        source="test",
        deadline=None,
        modality="remote",
    )
    assert evaluate_deterministic(opp, rules, today=TODAY) == (False, 0)


def test_rejects_excluded_keywords_even_with_matching_topic() -> None:
    rules = _rules()
    opp = Opportunity(
        title="Distributed Systems and Blockchain Consensus Grant",
        url="https://example.org/4",
        source="test",
        deadline=date(2026, 5, 20),
        modality="remote",
    )
    assert evaluate_deterministic(opp, rules, today=TODAY) == (False, 0)


def test_modality_filter_rejects_explicit_disallowed_modality_but_keeps_unknown() -> None:
    rules = _rules(allowed_modalities=["remote"])
    in_person = Opportunity(
        title="Distributed Systems Workshop",
        url="https://example.org/5",
        source="test",
        deadline=date(2026, 5, 25),
        modality="in-person",
    )
    unknown = Opportunity(
        title="Distributed Systems Workshop",
        url="https://example.org/6",
        source="test",
        deadline=date(2026, 5, 25),
        modality="unknown",
    )
    assert evaluate_deterministic(in_person, rules, today=TODAY)[0] is False
    assert evaluate_deterministic(unknown, rules, today=TODAY)[0] is True


def test_scoring_threshold_and_sorting() -> None:
    rules = _rules(min_score=3)
    high = Opportunity(
        title="Consensus and Distributed Systems Fellowship",
        url="https://example.org/high",
        source="test",
        deadline=date(2026, 6, 10),
        modality="remote",
    )
    medium = Opportunity(
        title="Research Grant",
        url="https://example.org/med",
        source="test",
        deadline=date(2026, 5, 15),
        modality="remote",
        summary="Open call for distributed systems tooling.",
    )
    low = Opportunity(
        title="General Open Source Event",
        url="https://example.org/low",
        source="test",
        deadline=None,
        modality="remote",
        summary="Includes a short grant session.",
    )

    accepted = filter_opportunities([low, medium, high], rules, today=TODAY)
    assert [opp.url for opp in accepted] == [high.url, medium.url]
    assert accepted[0].score > accepted[1].score


def test_llm_error_falls_back_cleanly_to_deterministic_result(monkeypatch: pytest.MonkeyPatch) -> None:
    def failing_post(*args: object, **kwargs: object) -> object:
        raise httpx.ConnectError("network unreachable")

    monkeypatch.setattr(httpx, "post", failing_post)

    opp = Opportunity(
        title="Distributed Systems Research Fellowship",
        url="https://example.org/fellowship",
        source="test",
        deadline=date(2026, 5, 30),
        modality="remote",
    )
    accepted = filter_opportunities(
        [opp],
        _rules(),
        today=TODAY,
        llm_api_key="dummy-key-for-test",
    )
    assert len(accepted) == 1
    assert accepted[0].llm_reason is None
    assert accepted[0].score >= 2


def test_rejects_past_years_and_past_2026_event_dates() -> None:
    ref_today = date(2026, 12, 7)
    rules = _rules()
    past_year = Opportunity(
        title="Distributed Systems Workshop 2024",
        url="https://example.org/old-2024",
        source="test",
        deadline=None,
        modality="remote",
    )
    past_2026_date = Opportunity(
        title="Kernel & eBPF Symposium",
        url="https://example.org/old-2026",
        source="test",
        deadline=None,
        modality="remote",
        summary="Held on October 15, 2026 in Zurich.",
    )
    past_url_year = Opportunity(
        title="VLDB Very Large Database",
        url="https://vldb.org/2023/",
        source="test",
        deadline=None,
        modality="hybrid",
    )
    past_month_year = Opportunity(
        title="AI Security Practitioner Conference (October 2026)",
        url="https://example.org/oct-2026",
        source="test",
        deadline=None,
        modality="remote",
    )
    assert evaluate_deterministic(past_year, rules, today=ref_today) == (False, 0)
    assert evaluate_deterministic(past_2026_date, rules, today=ref_today) == (False, 0)
    assert evaluate_deterministic(past_url_year, rules, today=ref_today) == (False, 0)
    assert evaluate_deterministic(past_month_year, rules, today=ref_today) == (False, 0)


def test_word_boundary_excludes_generic_talks_without_blocking_cryptography() -> None:
    rules = _rules(
        include_keywords=["cryptography", "distributed systems", "security"],
        exclude_keywords=["crypto", "beginners", "meetup", "101"],
        min_score=3,
    )
    meetup = Opportunity(
        title="Distributed Systems Meetup 101 for Beginners",
        url="https://example.org/meetup",
        source="test",
        deadline=date(2026, 6, 1),
        modality="remote",
    )
    crypto_research = Opportunity(
        title="Applied Cryptography and Distributed Systems Fellowship",
        url="https://example.org/crypto-research",
        source="test",
        deadline=date(2026, 6, 1),
        modality="remote",
    )
    assert evaluate_deterministic(meetup, rules, today=TODAY) == (False, 0)
    accepted, score = evaluate_deterministic(crypto_research, rules, today=TODAY)
    assert accepted is True
    assert score >= 3


def test_clean_text_does_not_emit_url_locator_warning() -> None:
    with warnings.catch_warnings(record=True) as captured:
        warnings.simplefilter("always", MarkupResemblesLocatorWarning)
        cleaned = clean_text("https://developers.events/all-events.json")
    assert cleaned == "https://developers.events/all-events.json"
    assert not [w for w in captured if issubclass(w.category, MarkupResemblesLocatorWarning)]
