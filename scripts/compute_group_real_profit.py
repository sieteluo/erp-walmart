from __future__ import annotations

import argparse
import json

from app.services.real_profit_service import RealProfitService


def main() -> None:
    parser = argparse.ArgumentParser(description="Compute monthly real profit inputs for a Walmart report group.")
    parser.add_argument("--store-code", required=True)
    parser.add_argument("--report-group", required=True)
    parser.add_argument("--start-date", required=True, help="YYYY-MM-DD")
    parser.add_argument("--end-date", required=True, help="YYYY-MM-DD")
    parser.add_argument("--shipping-dir", default="shipping")
    args = parser.parse_args()

    payload = RealProfitService().compute_group_month_real_profit(
        store_code=args.store_code,
        report_group=args.report_group,
        start_date=args.start_date,
        end_date=args.end_date,
        shipping_dir=args.shipping_dir,
    )
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
