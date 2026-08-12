#!/usr/bin/env python3
"""创建不含凭证的本地运行配置。"""

import argparse
import json
import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit


def sheet_url(value: str) -> str:
    parsed = urlsplit(value)
    parts = [part for part in parsed.path.split("/") if part]
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise argparse.ArgumentTypeError("目标 URL 必须是无用户信息的 https URL")
    if "sheets" not in parts or parts.index("sheets") + 1 >= len(parts):
        raise argparse.ArgumentTypeError("目标必须是飞书普通表格 /sheets/<token> URL")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description="初始化本地非敏感配置")
    parser.add_argument("--config", type=Path, default=Path.home() / ".config/xhs-creator-notes-to-feishu/config.json")
    parser.add_argument("--url", required=True, type=sheet_url, help="飞书普通表格 URL")
    parser.add_argument("--task-space", default="xhs-creator-export")
    parser.add_argument("--run-root", type=Path, default=Path.home() / ".local/share/xhs-creator-notes-to-feishu/runs")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    if args.config.exists() and not args.force:
        raise SystemExit(f"配置已存在，拒绝覆盖：{args.config}；需要覆盖时使用 --force")
    payload = {
        "version": 1,
        "task_space": args.task_space,
        "spreadsheet_url": args.url,
        "run_root": str(args.run_root.expanduser()),
    }
    args.config.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    args.run_root.expanduser().mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=args.config.parent, delete=False) as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        temporary = Path(handle.name)
    os.chmod(temporary, 0o600)
    os.replace(temporary, args.config)
    print(f"CONFIG={args.config}")
    print(f"RUN_ROOT={args.run_root.expanduser()}")
    print("配置不保存 App Secret、OAuth token 或小红书凭证")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
