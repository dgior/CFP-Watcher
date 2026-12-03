"""Alert formatters and delivery handlers for stdout, Telegram, and Discord."""

from __future__ import annotations

import html
import logging
import sys

import httpx

from cfp_watcher.config import AppConfig
from cfp_watcher.models import Opportunity


logger = logging.getLogger(__name__)


def _format_deadline(opp: Opportunity) -> str:
    return opp.deadline.isoformat() if opp.deadline else "N/A"


def format_console_report(opportunities: list[Opportunity]) -> str:
    """Render opportunities as a compact plain-text digest for terminal output."""
    lines = [f"Found {len(opportunities)} relevant opportunity(ies):", ""]
    for opp in opportunities:
        lines.append(f"[score={opp.score}] {opp.title} ({opp.category} | {opp.modality})")
        lines.append(
            f"  Org: {opp.organization} | Deadline: {_format_deadline(opp)} | Source: {opp.source}"
        )
        lines.append(f"  Link: {opp.url}")
        note = opp.llm_reason or opp.summary
        if note:
            lines.append(f"  Note: {note[:180]}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _format_telegram_entry(opp: Opportunity) -> str:
    title = html.escape(opp.title)
    org = html.escape(opp.organization)
    source = html.escape(opp.source)
    url = html.escape(opp.url, quote=True)
    deadline = _format_deadline(opp)
    parts = [
        f'• <a href="{url}"><b>{title}</b></a> [{opp.category} | {opp.modality}]',
        f"  Org: {org} | Deadline: <code>{deadline}</code> | Score: {opp.score} ({source})",
    ]
    note = opp.llm_reason or opp.summary
    if note:
        parts.append(f"  {html.escape(note[:160])}")
    return "\n".join(parts)


def send_telegram(
    opportunities: list[Opportunity],
    bot_token: str,
    chat_id: str,
    timeout: float = 15.0,
) -> bool:
    """Send opportunities to a Telegram chat in chunks under the 4096-character API limit."""
    endpoint = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    header = f"<b>CFP Watcher ({len(opportunities)} new)</b>\n\n"
    chunks: list[str] = []
    current = header

    for opp in opportunities:
        entry = _format_telegram_entry(opp) + "\n\n"
        if len(current) + len(entry) > 3800:
            chunks.append(current.rstrip())
            current = entry
        else:
            current += entry
    if current.strip():
        chunks.append(current.rstrip())

    try:
        with httpx.Client(timeout=timeout) as client:
            for chunk in chunks:
                resp = client.post(
                    endpoint,
                    json={
                        "chat_id": chat_id,
                        "text": chunk,
                        "parse_mode": "HTML",
                        "disable_web_page_preview": True,
                    },
                )
                resp.raise_for_status()
        logger.info("Sent %d opportunity alert(s) to Telegram.", len(opportunities))
        return True
    except httpx.HTTPError as exc:
        logger.error("Failed to send Telegram alert: %s", exc)
        return False


def send_discord(
    opportunities: list[Opportunity],
    webhook_url: str,
    timeout: float = 15.0,
) -> bool:
    """Send opportunities to a Discord webhook using compact embeds (max 10 per request)."""
    embeds = []
    for opp in opportunities:
        description = (opp.llm_reason or opp.summary)[:240]
        embeds.append(
            {
                "title": opp.title[:256],
                "url": opp.url,
                "description": description or None,
                "fields": [
                    {"name": "Organization", "value": opp.organization[:100], "inline": True},
                    {"name": "Deadline", "value": _format_deadline(opp), "inline": True},
                    {"name": "Modality / Score", "value": f"{opp.modality} | {opp.score}", "inline": True},
                ],
                "footer": {"text": f"{opp.source} ({opp.category})"},
            }
        )

    try:
        with httpx.Client(timeout=timeout) as client:
            for idx in range(0, len(embeds), 10):
                batch = embeds[idx : idx + 10]
                payload = {
                    "content": f"CFP Watcher: {len(opportunities)} new technical opportunity(ies)" if idx == 0 else None,
                    "embeds": batch,
                }
                resp = client.post(webhook_url, json=payload)
                resp.raise_for_status()
        logger.info("Sent %d opportunity alert(s) to Discord.", len(opportunities))
        return True
    except httpx.HTTPError as exc:
        logger.error("Failed to send Discord alert: %s", exc)
        return False


def notify(opportunities: list[Opportunity], config: AppConfig, dry_run: bool = False) -> bool:
    """Dispatch alerts to configured channels or stdout during dry-run."""
    if not opportunities:
        logger.info("No new relevant opportunities to notify.")
        return True

    if dry_run:
        sys.stdout.write(format_console_report(opportunities))
        return True

    has_telegram = bool(config.telegram_bot_token and config.telegram_chat_id)
    has_discord = bool(config.discord_webhook_url)

    if not has_telegram and not has_discord:
        logger.warning("No Telegram or Discord credentials configured; printing alerts to stdout.")
        sys.stdout.write(format_console_report(opportunities))
        return True

    ok = True
    if has_telegram:
        ok = send_telegram(
            opportunities,
            bot_token=config.telegram_bot_token or "",
            chat_id=config.telegram_chat_id or "",
            timeout=config.request_timeout,
        ) and ok
    if has_discord:
        ok = send_discord(
            opportunities,
            webhook_url=config.discord_webhook_url or "",
            timeout=config.request_timeout,
        ) and ok
    return ok
