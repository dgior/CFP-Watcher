"""CLI entry point orchestrating collection, deduplication, filtering, and alerts."""

from __future__ import annotations

import argparse
import logging
import os
import sys

from cfp_watcher.collectors import collect_all
from cfp_watcher.config import load_config
from cfp_watcher.filter import filter_opportunities
from cfp_watcher.notifier import notify
from cfp_watcher.storage import OpportunityStore


logger = logging.getLogger("cfp_watcher")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cfp-watcher",
        description="Monitor distributed systems CFPs, OSS grants, and research fellowships.",
    )
    parser.add_argument(
        "--config",
        help="Path to sources YAML file (default: CFP_CONFIG_PATH or config/sources.yaml).",
    )
    parser.add_argument(
        "--db-path",
        help="Path to SQLite database file (default: CFP_DB_PATH or data/cfp_watcher.db).",
    )
    parser.add_argument(
        "--min-score",
        type=int,
        help="Override minimum deterministic relevance score.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print matching opportunities to stdout without sending webhooks or updating SQLite.",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable debug logging.",
    )
    return parser


def _configure_logging(verbose: bool) -> None:
    level_name = "DEBUG" if verbose else os.getenv("LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def run(argv: list[str] | None = None) -> int:
    """Execute one full monitoring cycle and return a process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    _configure_logging(args.verbose)

    try:
        config = load_config(
            config_path=args.config,
            db_path_override=args.db_path,
            min_score_override=args.min_score,
        )
    except (FileNotFoundError, ValueError) as exc:
        logger.error("Configuration error: %s", exc)
        return 1

    collected = collect_all(config.sources, timeout=config.request_timeout)
    logger.info("Total collected items across sources: %d", len(collected))

    with OpportunityStore(config.db_path) as store:
        unseen = store.filter_new(collected)
        logger.info("Unseen items after deduplication: %d", len(unseen))

        accepted = filter_opportunities(
            unseen,
            rules=config.filters,
            llm_api_key=config.llm_api_key,
            llm_base_url=config.llm_base_url,
            llm_model=config.llm_model,
            timeout=config.request_timeout,
        )
        logger.info("Opportunities passing filter threshold: %d", len(accepted))

        if args.dry_run:
            notify(accepted, config, dry_run=True)
            return 0

        accepted_uids = {opp.uid for opp in accepted}
        rejected = [opp for opp in unseen if opp.uid not in accepted_uids]
        # Persist rejected items immediately so they are not re-scored on future cron runs.
        store.save_many(rejected, notified=False)

        if not accepted:
            return 0

        delivered = notify(accepted, config, dry_run=False)
        if not delivered:
            logger.error("Notification delivery failed; keeping accepted items unrecorded for retry.")
            return 1

        store.save_many(accepted, notified=True)

    return 0


def main() -> None:
    sys.exit(run())


if __name__ == "__main__":
    main()
