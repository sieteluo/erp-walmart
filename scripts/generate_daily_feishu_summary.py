from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
import subprocess
import sys
import shutil

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.services.daily_feishu_summary_service import DailyFeishuSummaryService


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate a Walmart daily Feishu summary message.")
    parser.add_argument(
        "--date",
        dest="anchor_date",
        default="",
        help="Anchor date in YYYY-MM-DD. The summary uses the previous business day.",
    )
    parser.add_argument(
        "--store",
        dest="stores",
        action="append",
        default=[],
        help="Optional store_code filter. Repeat for multiple stores.",
    )
    parser.add_argument(
        "--send",
        action="store_true",
        help="Send the generated message through lark-cli.",
    )
    parser.add_argument(
        "--chat-id",
        default="",
        help="Feishu chat id (oc_xxx). Required when using --send unless --user-id is provided.",
    )
    parser.add_argument(
        "--user-id",
        default="",
        help="Feishu user open_id (ou_xxx). Required when using --send unless --chat-id is provided.",
    )
    parser.add_argument(
        "--as",
        dest="identity",
        default="bot",
        help="Feishu identity type for lark-cli, usually bot or user. Default: bot.",
    )
    parser.add_argument(
        "--dry-run-send",
        action="store_true",
        help="Preview the lark-cli send request without executing it.",
    )
    return parser.parse_args()


def send_with_lark_cli(message: str, args: argparse.Namespace) -> subprocess.CompletedProcess:
    if not args.chat_id and not args.user_id:
        raise ValueError("Using --send requires --chat-id or --user-id.")
    executable = shutil.which("lark-cli") or shutil.which("lark-cli.cmd")
    if not executable:
        raise FileNotFoundError("lark-cli executable was not found in PATH.")
    command = [
        executable,
        "im",
        "+messages-send",
        "--as",
        str(args.identity or "bot"),
        "--text",
        message,
    ]
    if args.chat_id:
        command.extend(["--chat-id", args.chat_id])
    if args.user_id:
        command.extend(["--user-id", args.user_id])
    if args.dry_run_send:
        command.append("--dry-run")
    return subprocess.run(command, check=True, capture_output=True, text=True)


def main() -> int:
    args = parse_args()
    anchor_date = datetime.strptime(args.anchor_date, "%Y-%m-%d").date() if args.anchor_date else None
    service = DailyFeishuSummaryService()
    payload = service.build_summary_payload(anchor_date=anchor_date, store_codes=args.stores or None)
    message = service.build_message(payload)
    print(message)
    if args.send:
        try:
            result = send_with_lark_cli(message=message, args=args)
        except subprocess.CalledProcessError as exc:
            print("\n[Lark CLI Error]")
            if exc.stdout and exc.stdout.strip():
                print(exc.stdout.strip())
            if exc.stderr and exc.stderr.strip():
                print(exc.stderr.strip())
            return exc.returncode or 1
        if result.stdout.strip():
            print("\n[Lark CLI]")
            print(result.stdout.strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
