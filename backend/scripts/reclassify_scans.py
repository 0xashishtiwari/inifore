"""Reclassify persisted scan findings with the current scanner rules.

Safe strategy for scans persisted before a classification fix:
derived fields (api_classification, integration_category, keys,
features, importance, hostname/base URL) are recomputed from the
preserved raw evidence; rows and history are never deleted.
Monitored-API keys are then remapped to the canonical
``provider:<id>`` scheme.

Usage (from backend/):
    uv run python scripts/reclassify_scans.py --dry-run   # report only
    uv run python scripts/reclassify_scans.py             # apply
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import SessionLocal
from app.services import monitoring_service, repository_scan_service


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run", action="store_true", help="report changes without committing"
    )
    args = parser.parse_args()

    db = SessionLocal()
    try:
        result = repository_scan_service.reclassify_all_findings(
            db, dry_run=args.dry_run
        )
        remap = monitoring_service.remap_monitored_api_keys(
            db, commit=not args.dry_run
        )
        if args.dry_run:
            db.rollback()
        print(
            json.dumps(
                {
                    "dry_run": args.dry_run,
                    "scans": result["scans"],
                    "findings": result["findings"],
                    "changed": result["changed"],
                    "monitored_key_remap": remap,
                    "per_scan": result["results"],
                },
                indent=2,
                default=str,
            )
        )
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
