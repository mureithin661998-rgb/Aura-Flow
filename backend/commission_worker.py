"""Background worker entry point for delayed referral commissions.

Usage:
    python backend/commission_worker.py --limit 200

Run this every 5-15 minutes from cron/Task Scheduler.
"""

from __future__ import annotations

import argparse
import json
import logging

from database import get_db
from services.referral_service import process_due_commissions

logger = logging.getLogger(__name__)


def run(limit: int) -> dict:
    db = get_db()
    try:
        summary = process_due_commissions(db, limit=limit)
        db.commit()
        return summary
    finally:
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Process delayed referral commissions")
    parser.add_argument("--limit", type=int, default=100, help="Max earnings to process per run")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    try:
        summary = run(limit=max(1, min(int(args.limit), 1000)))
        print(json.dumps(summary, indent=2))
        return 0
    except Exception:
        logger.exception("Commission worker failed")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
