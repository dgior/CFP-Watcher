"""Deterministic filtering rules with optional LLM relevance check and summary."""

from __future__ import annotations

from datetime import date
import json
import logging

import httpx

from cfp_watcher.models import FilterConfig, Opportunity


logger = logging.getLogger(__name__)


def evaluate_deterministic(
    opp: Opportunity,
    rules: FilterConfig,
    today: date | None = None,
) -> tuple[bool, int]:
    """Apply hard deadline, modality, and keyword rules; return (accepted, score)."""
    ref_today = today or date.today()

    if opp.deadline is None:
        if not rules.allow_missing_deadline:
            return False, 0
    else:
        if opp.deadline < ref_today:
            return False, 0
        if (
            rules.max_days_until_deadline is not None
            and (opp.deadline - ref_today).days > rules.max_days_until_deadline
        ):
            return False, 0

    if (
        rules.allowed_modalities
        and opp.modality != "unknown"
        and opp.modality not in rules.allowed_modalities
    ):
        return False, 0

    title_lower = opp.title.lower()
    body_lower = f"{opp.organization} {opp.summary}".lower()
    full_text = f"{title_lower} {body_lower}"

    for bad_kw in rules.exclude_keywords:
        if bad_kw in full_text:
            return False, 0

    score = 0
    for kw in dict.fromkeys(rules.include_keywords):
        if kw in title_lower:
            score += 2
        elif kw in body_lower:
            score += 1

    if opp.deadline is not None:
        score += 1

    return score >= rules.min_score, score


def _strip_json_fences(raw: str) -> str:
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if len(lines) >= 2 and lines[-1].strip() == "```":
            return "\n".join(lines[1:-1]).strip()
    return cleaned


def evaluate_with_llm(
    opp: Opportunity,
    api_key: str,
    base_url: str = "https://api.openai.com/v1",
    model: str = "gpt-4o-mini",
    timeout: float = 15.0,
) -> tuple[bool, str | None]:
    """Ask an OpenAI-compatible model to verify niche relevance and summarize; fall back on error."""
    prompt = (
        "Classify if this technical opportunity fits a systems engineering student interested in "
        "distributed systems workshops/CFPs, open-source grants, or research fellowships/internships. "
        'Reply strictly as JSON: {"relevant": true|false, "summary": "<max 20 words>"}.\n\n'
        f"Title: {opp.title}\n"
        f"Category: {opp.category}\n"
        f"Organization: {opp.organization}\n"
        f"Modality: {opp.modality}\n"
        f"Deadline: {opp.deadline.isoformat() if opp.deadline else 'unspecified'}\n"
        f"Details: {opp.summary[:300]}"
    )

    try:
        response = httpx.post(
            f"{base_url.rstrip('/')}/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "temperature": 0,
                "messages": [{"role": "user", "content": prompt}],
            },
            timeout=timeout,
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        parsed = json.loads(_strip_json_fences(content))
        relevant = bool(parsed.get("relevant", True))
        summary = str(parsed.get("summary", "")).strip() or None
        return relevant, summary
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
        logger.warning("LLM check failed for '%s', using deterministic score: %s", opp.title, exc)
        return True, None


def filter_opportunities(
    opportunities: list[Opportunity],
    rules: FilterConfig,
    today: date | None = None,
    llm_api_key: str | None = None,
    llm_base_url: str = "https://api.openai.com/v1",
    llm_model: str = "gpt-4o-mini",
    timeout: float = 15.0,
) -> list[Opportunity]:
    """Filter, score, and sort relevant opportunities."""
    accepted: list[Opportunity] = []

    for opp in opportunities:
        passed, score = evaluate_deterministic(opp, rules, today=today)
        if not passed:
            continue

        opp.score = score
        if llm_api_key:
            llm_ok, reason = evaluate_with_llm(
                opp,
                api_key=llm_api_key,
                base_url=llm_base_url,
                model=llm_model,
                timeout=timeout,
            )
            if not llm_ok:
                logger.debug("Dropped by LLM classifier: %s", opp.title)
                continue
            opp.llm_reason = reason

        accepted.append(opp)

    accepted.sort(key=lambda o: (-o.score, o.deadline or date.max, o.title.lower()))
    return accepted
