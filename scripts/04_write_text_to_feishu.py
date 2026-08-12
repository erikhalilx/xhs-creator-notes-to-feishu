#!/usr/bin/env python3
"""将已确认的笔记文本追加计划安全写入飞书普通表格。"""

import argparse
import csv
import hashlib
import io
import json
import os
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

TEXT_HEADERS = ["账号名称", "标题", "笔记ID", "发布日期", "正文"]
MAX_IMAGES_CAP = 40
MAX_SHEET_ROWS = 10000
READ_RANGE = f"A1:AS{MAX_SHEET_ROWS}"


def sheet_url(value: str) -> str:
    parsed = urlsplit(value)
    parts = [part for part in parsed.path.split("/") if part]
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise argparse.ArgumentTypeError("目标 URL 必须是无用户信息的 https URL")
    if "sheets" not in parts or parts.index("sheets") + 1 >= len(parts):
        raise argparse.ArgumentTypeError("目标 URL 路径必须包含 /sheets/<token>")
    return value


def spreadsheet_token(url: str) -> str:
    parts = [part for part in urlsplit(url).path.split("/") if part]
    return parts[parts.index("sheets") + 1]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="按 dry-run 确认计划增量追加笔记文本")
    parser.add_argument("--input", required=True, type=Path, help="笔记 JSON 文件")
    parser.add_argument("--url", required=True, type=sheet_url, help="目标表格 URL")
    parser.add_argument("--sheet-id", required=True, help="目标子表 ID")
    parser.add_argument("--manifest", required=True, type=Path, help="确认计划 manifest JSON")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="只读生成并保存确认计划")
    mode.add_argument("--yes", action="store_true", help="执行既有 dry-run 确认计划")
    return parser.parse_args()


def find_lark_cli() -> str:
    configured = os.environ.get("LARK_CLI")
    candidate = os.path.expanduser(configured) if configured else shutil.which("lark-cli")
    if not candidate or not os.path.isfile(candidate) or not os.access(candidate, os.X_OK):
        raise SystemExit("找不到 lark-cli；请设置 LARK_CLI 或加入 PATH")
    return candidate


def parse_json_output(stdout: str) -> dict[str, Any]:
    text = stdout.strip()
    try:
        value = json.loads(text)
        if isinstance(value, dict):
            return value
    except json.JSONDecodeError:
        pass
    for line in reversed(text.splitlines()):
        try:
            value = json.loads(line)
            if isinstance(value, dict):
                return value
        except json.JSONDecodeError:
            continue
    raise RuntimeError("lark-cli 未返回可解析的 JSON")


def run_lark(cli: str, args: list[str], stdin: str | None = None) -> dict[str, Any]:
    result = subprocess.run([cli, *args], input=stdin, capture_output=True, text=True, timeout=120)
    if result.returncode != 0:
        raise RuntimeError(f"lark-cli 失败：{(result.stderr.strip() or '命令执行失败')[:300]}")
    payload = parse_json_output(result.stdout)
    if not payload.get("ok"):
        raise RuntimeError("lark-cli 返回 ok=false")
    return payload


def normalize_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (str, int, float, bool)):
        return str(value).strip()
    if isinstance(value, dict):
        for key in ("value", "text", "formatted_value", "formattedValue"):
            if key in value:
                return normalize_cell(value[key])
        if "rich_text" in value:
            return "".join(normalize_cell(item) for item in value["rich_text"])
    if isinstance(value, list):
        return "".join(normalize_cell(item) for item in value)
    return ""


def extract_rows(payload: dict[str, Any]) -> list[list[str]]:
    data: Any = payload.get("data", payload)
    candidates: list[Any] = []
    if isinstance(data, dict):
        candidates.extend([
            data.get("values"), data.get("cells"), data.get("rows"),
            (data.get("valueRange") or {}).get("values") if isinstance(data.get("valueRange"), dict) else None,
            (data.get("value_range") or {}).get("values") if isinstance(data.get("value_range"), dict) else None,
        ])
    for candidate in candidates:
        if isinstance(candidate, list):
            rows = []
            for row in candidate:
                raw_row = row.get("values", row.get("cells", [])) if isinstance(row, dict) else row
                if isinstance(raw_row, list):
                    rows.append([normalize_cell(cell) for cell in raw_row])
            return rows
    return []


def load_notes(path: Path) -> tuple[list[dict[str, Any]], str, str]:
    raw = path.read_bytes()
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, list) or not data or not all(isinstance(note, dict) for note in data):
        raise ValueError("输入 JSON 必须是非空对象数组")
    notes = sorted(data, key=lambda note: str(note.get("date", "")))
    seen: set[str] = set()
    accounts: set[str] = set()
    for note in notes:
        note_id = str(note.get("noteId") or "").strip()
        account = str(note.get("accountName") or "").strip()
        if not note_id:
            raise ValueError("每条笔记必须包含非空 noteId")
        if note_id in seen:
            raise ValueError(f"输入包含重复 noteId：{note_id}")
        if not account:
            raise ValueError("每条笔记必须包含非空 accountName")
        seen.add(note_id)
        accounts.add(account)
    if len(accounts) != 1:
        raise ValueError("04 仅接受单账号输入")
    return notes, hashlib.sha256(raw).hexdigest(), next(iter(accounts))


def sheet_state(rows: list[list[str]]) -> dict[str, Any]:
    occupied_rows = [index for index, row in enumerate(rows, start=1) if any(row)]
    empty_sheet = not occupied_rows
    header = (rows[0] + [""] * len(TEXT_HEADERS))[:len(TEXT_HEADERS)] if rows else [""] * len(TEXT_HEADERS)
    if not empty_sheet and header != TEXT_HEADERS:
        raise SystemExit("拒绝写入：非空表的 A1:E1 表头与预期不一致")
    existing_ids = sorted({row[2] for row in rows[1:] if len(row) > 2 and row[2]})
    last_row = max(occupied_rows, default=0)
    return {"empty_sheet": empty_sheet, "header": header, "existing_ids": existing_ids, "last_row": last_row}


def make_plan(notes: list[dict[str, Any]], data_hash: str, account: str, url: str, sheet_id: str, state: dict[str, Any]) -> dict[str, Any]:
    existing = set(state["existing_ids"])
    new_notes = [note for note in notes if str(note["noteId"]).strip() not in existing]
    start_row = 2 if state["empty_sheet"] else state["last_row"] + 1
    return {
        "version": 2,
        "mode": "dry-run",
        "status": "planned",
        "target": {"spreadsheet_token": spreadsheet_token(url), "sheet_id": sheet_id, "accounts": [account]},
        "data_sha256": data_hash,
        "new_note_ids": [str(note["noteId"]).strip() for note in new_notes],
        "start_row": start_row,
        "end_row": start_row + len(new_notes) - 1 if new_notes else start_row - 1,
        "initialized_empty_sheet": state["empty_sheet"] and bool(new_notes),
        "confirmed_state": {
            "read_range": READ_RANGE,
            "header": state["header"],
            "existing_ids": state["existing_ids"],
            "start_row": start_row,
        },
    }


def csv_text(rows: list[list[Any]]) -> str:
    output = io.StringIO(newline="")
    csv.writer(output, quoting=csv.QUOTE_ALL, lineterminator="\n").writerows(rows)
    return output.getvalue()


def atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
        temporary = Path(handle.name)
    os.replace(temporary, path)


def load_manifest(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit("真实写入要求既有 dry-run manifest；文件不存在")
    if not isinstance(value, dict) or value.get("mode") != "dry-run" or value.get("status") != "planned":
        raise SystemExit("真实写入只接受 mode=dry-run、status=planned 的既有 manifest")
    return value


def main() -> int:
    args = parse_args()
    cli = find_lark_cli()
    notes, data_hash, account = load_notes(args.input)
    current_rows = extract_rows(run_lark(cli, [
        "sheets", "+cells-get", "--url", args.url, "--sheet-id", args.sheet_id,
        "--range", READ_RANGE, "--as", "user",
    ]))
    state = sheet_state(current_rows)
    calculated = make_plan(notes, data_hash, account, args.url, args.sheet_id, state)

    if args.dry_run:
        if args.manifest.exists():
            existing = load_manifest(args.manifest)
            if existing != calculated:
                raise SystemExit("既有 dry-run manifest 与当前计划不同；拒绝重规划或覆盖")
            print("既有确认计划完全匹配；未覆盖 manifest")
        else:
            atomic_json(args.manifest, calculated)
        manifest = calculated
    else:
        manifest = load_manifest(args.manifest)
        if manifest != calculated:
            raise SystemExit("表格或输入已变化：header、existing IDs 或 start row 与确认计划不完全匹配；停止写入")

    new_ids = manifest["new_note_ids"]
    by_id = {str(note["noteId"]).strip(): note for note in notes}
    new_notes = [by_id[note_id] for note_id in new_ids]
    print(f"新增笔记：{len(new_notes)}")
    print(f"START_ROW={manifest['start_row']}")
    print(f"END_ROW={manifest['end_row']}")
    print(f"MANIFEST={args.manifest}")
    if args.dry_run:
        print("DRY_RUN=1；确认计划已保存，未写入表格")
        return 0

    if new_notes:
        data_rows = [[note["accountName"], note.get("title", ""), str(note["noteId"]).strip(), note.get("date", ""), note.get("body", "")] for note in new_notes]
        if state["empty_sheet"]:
            max_images = min(max((len(note.get("images") or []) for note in notes), default=0), MAX_IMAGES_CAP)
            payload = csv_text([TEXT_HEADERS + [f"配图{index}" for index in range(1, max_images + 1)]] + data_rows)
            write_start = "A1"
        else:
            payload = csv_text(data_rows)
            write_start = f"A{manifest['start_row']}"
        run_lark(cli, [
            "sheets", "+csv-put", "--url", args.url, "--sheet-id", args.sheet_id,
            "--start-cell", write_start, "--as", "user", "--csv", "-",
        ], stdin=payload)

    completed = dict(manifest)
    completed["mode"] = "write"
    completed["status"] = "completed"
    completed["completed_at"] = datetime.now(timezone.utc).isoformat()
    completed["plan"] = manifest
    atomic_json(args.manifest, completed)
    print(f"已安全追加 {len(new_notes)} 行；manifest 已原子标记为 write/completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
