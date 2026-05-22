from __future__ import annotations

import argparse
import sys
from pathlib import Path

if __package__ in (None, ""):
    project_root = Path(__file__).resolve().parents[1]
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))

from app.services.replenishment_service import ReplenishmentService


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate WFS replenishment plan from the local database.")
    parser.add_argument("--start-date", default="", help="Start date in YYYY-MM-DD")
    parser.add_argument("--end-date", default="", help="End date in YYYY-MM-DD")
    parser.add_argument("--store-code", default="", help="Store code filter")
    parser.add_argument("--brand", default="", help="Brand filter")
    parser.add_argument("--report-group", default="", help="Report group filter")
    parser.add_argument("--cycle-days", type=int, default=60, help="Replenishment cycle days")
    parser.add_argument("--output-dir", default="", help="Confirmed output directory for Excel export")
    parser.add_argument("--version", type=int, default=1, help="Excel version suffix")
    args = parser.parse_args()

    service = ReplenishmentService()
    payload = service.build_plan(
        start_date=args.start_date or None,
        end_date=args.end_date or None,
        store_code=args.store_code,
        brand=args.brand,
        report_group=args.report_group,
        replenishment_cycle_days=args.cycle_days,
    )

    print(f"Generated replenishment plan: {len(payload['rows'])} SKU(s)")
    print(f"Window: {payload['start_date']} -> {payload['end_date']}")
    for row in payload["rows"][:20]:
        print(f"{row['store']} | {row['sku']} | {row['final_daily_sales']:.2f}/day | {row['suggested_action']} | ship {row['rounded_ship_qty']}")

    if args.output_dir:
        output_path = service.export_plan_workbook(payload, output_dir=args.output_dir, report_date=payload["end_date"], version=args.version)
        print(f"Exported workbook: {output_path}")
    else:
        print("No Excel exported. Pass --output-dir after confirming the target directory.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
