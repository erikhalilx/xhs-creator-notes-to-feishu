#!/usr/bin/env python3
"""从小红书笔记 JSON 生成本地 Markdown。"""

import argparse
import json
from datetime import datetime
from pathlib import Path
from typing import Any


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="从笔记 JSON 生成 Markdown 报告")
    parser.add_argument("--input", required=True, type=Path, help="输入 JSON 文件")
    parser.add_argument("--output", required=True, type=Path, help="输出 Markdown 文件")
    parser.add_argument("--force", action="store_true", help="允许覆盖已存在的输出文件")
    return parser.parse_args()


def load_notes(path: Path) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, list):
        raise ValueError("输入 JSON 顶层必须是数组")
    if not all(isinstance(note, dict) for note in data):
        raise ValueError("输入数组中的每一项都必须是对象")
    return sorted(data, key=lambda note: str(note.get("date", "")))


def build_markdown(notes: list[dict[str, Any]]) -> str:
    lines = ["# 小红书图文笔记数据采集报告\n"]
    if notes:
        account = str(notes[0].get("accountName") or "未提供")
        dates = [str(note.get("date", "")) for note in notes if note.get("date")]
        lines.append(f"> 账号：{account}\n")
        lines.append(f"> 采集时间：{datetime.now().strftime('%Y-%m-%d')}\n")
        lines.append(f"> 笔记总数：{len(notes)} 篇\n")
        if dates:
            lines.append(f"> 时间范围：{min(dates)} 至 {max(dates)}\n")
    else:
        lines.append("> 采集时间：{}\n".format(datetime.now().strftime("%Y-%m-%d")))
        lines.append("> 笔记总数：0 篇\n")
        lines.append("> 未发现笔记数据。\n")
    lines.append("---\n")

    for index, note in enumerate(notes, start=1):
        title = str(note.get("title") or "无标题")
        lines.append(f"## {index}. {title}\n")
        lines.append(f"- **账号名称**：{note.get('accountName', '')}\n")
        lines.append(f"- **发布时间**：{note.get('date', '')}\n")
        lines.append(f"- **笔记ID**：{note.get('noteId', '')}\n")
        lines.append("\n### 正文\n")
        lines.append(f"{note.get('body', '')}\n")
        images = note.get("images") or []
        if isinstance(images, list) and images:
            lines.append(f"\n### 配图（{len(images)}张）\n")
            for image_index, image_url in enumerate(images, start=1):
                lines.append(f"![配图{image_index}]({image_url})\n")
        lines.append("\n---\n")
    return "\n".join(lines)


def main() -> int:
    args = parse_args()
    if args.output.exists() and not args.force:
        raise SystemExit(f"拒绝覆盖已存在文件：{args.output}（使用 --force 明确允许）")
    notes = load_notes(args.input)
    content = build_markdown(notes)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(content, encoding="utf-8")
    image_count = sum(len(note.get("images") or []) for note in notes)
    print(f"Markdown 已保存：{args.output}")
    print(f"笔记：{len(notes)}，图片：{image_count}，字符：{len(content)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
