#!/usr/bin/env python3
"""按账号名查找或创建飞书普通表格子表。"""

import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

SHEET_COL_COUNT = 45
SHEET_ROW_COUNT = 300


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="查找或创建账号对应的飞书子表")
    parser.add_argument("--input", required=True, type=Path, help="笔记 JSON 文件")
    parser.add_argument("--url", required=True, type=validate_sheet_url, help="目标飞书普通表格 URL")
    parser.add_argument("--sheet-name", help="覆盖由数据读取的子表名")
    parser.add_argument("--dry-run", action="store_true", help="只查询并输出创建计划")
    parser.add_argument("--yes", action="store_true", help="确认在缺少子表时执行创建")
    return parser.parse_args()


def validate_sheet_url(value: str) -> str:
    parsed = urlsplit(value)
    parts = [part for part in parsed.path.split("/") if part]
    if parsed.scheme != "https" or not parsed.hostname or "sheets" not in parts:
        raise argparse.ArgumentTypeError("目标 URL 必须使用 https 且路径包含 /sheets/<token>")
    index = parts.index("sheets")
    if index + 1 >= len(parts) or not parts[index + 1]:
        raise argparse.ArgumentTypeError("目标 URL 缺少 spreadsheet token")
    if parsed.username or parsed.password:
        raise argparse.ArgumentTypeError("目标 URL 不得包含用户信息")
    return value


def find_lark_cli() -> str:
    configured = os.environ.get("LARK_CLI")
    candidate = os.path.expanduser(configured) if configured else shutil.which("lark-cli")
    if not candidate or not os.path.isfile(candidate) or not os.access(candidate, os.X_OK):
        raise SystemExit("找不到 lark-cli；请设置 LARK_CLI 或加入 PATH")
    return candidate


def parse_cli_json(stdout: str) -> dict[str, Any]:
    text = stdout.strip()
    try:
        value = json.loads(text)
        return value if isinstance(value, dict) else {"ok": False, "data": value}
    except json.JSONDecodeError:
        for line in reversed(text.splitlines()):
            try:
                value = json.loads(line)
                if isinstance(value, dict):
                    return value
            except json.JSONDecodeError:
                continue
    raise RuntimeError("lark-cli 未返回可解析的 JSON")


def run_json(cli: str, args: list[str]) -> dict[str, Any]:
    result = subprocess.run([cli, *args], capture_output=True, text=True, timeout=90)
    if result.returncode != 0:
        message = result.stderr.strip() or "命令执行失败"
        raise RuntimeError(f"lark-cli 失败：{message[:300]}")
    return parse_cli_json(result.stdout)


def load_account_name(path: Path, override: str | None) -> str:
    with path.open("r", encoding="utf-8") as handle:
        notes = json.load(handle)
    if not isinstance(notes, list) or not notes or not all(isinstance(note, dict) for note in notes):
        raise ValueError("数据文件必须包含非空笔记对象数组")
    accounts = {str(note.get("accountName") or "").strip() for note in notes}
    if "" in accounts:
        raise ValueError("每条笔记必须包含非空 accountName")
    if len(accounts) != 1:
        raise ValueError("05 仅接受单账号输入")
    account = next(iter(accounts))
    if override is not None:
        override = override.strip()
        if not override:
            raise ValueError("--sheet-name 不得为空")
        if override != account:
            raise ValueError("--sheet-name 必须与输入中的唯一 accountName 一致")
    return account


def main() -> int:
    args = parse_args()
    cli = find_lark_cli()
    account_name = load_account_name(args.input, args.sheet_name)
    info = run_json(cli, ["sheets", "+workbook-info", "--url", args.url, "--as", "user"])
    if not info.get("ok"):
        raise RuntimeError("workbook-info 返回失败")

    sheets = info.get("data", {}).get("sheets", [])
    for sheet in sheets if isinstance(sheets, list) else []:
        if isinstance(sheet, dict) and sheet.get("sheet_name") == account_name:
            sheet_id = sheet.get("sheet_id")
            if not sheet_id:
                raise RuntimeError("已存在子表缺少 sheet_id")
            print("子表已存在，将复用")
            print(f"SHEET_ID={sheet_id}")
            return 0

    print(f"计划创建子表：名称={account_name!r}，列数={SHEET_COL_COUNT}，行数={SHEET_ROW_COUNT}")
    if args.dry_run:
        print("DRY_RUN=1")
        return 0
    if not args.yes:
        raise SystemExit("需要创建子表；请使用 --yes 明确确认，或使用 --dry-run 查看计划")

    created = run_json(cli, [
        "sheets", "+sheet-create", "--url", args.url, "--title", account_name,
        "--col-count", str(SHEET_COL_COUNT), "--row-count", str(SHEET_ROW_COUNT), "--as", "user",
    ])
    if not created.get("ok"):
        raise RuntimeError("sheet-create 返回失败")
    sheet_id = created.get("data", {}).get("sheet_id")
    if not sheet_id:
        raise RuntimeError("sheet-create 未返回 sheet_id")
    print("子表创建成功")
    print(f"SHEET_ID={sheet_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
