#!/usr/bin/env python3
"""安全下载、上传并将新增笔记图片追加到飞书普通表格。"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

MAX_IMAGES_CAP = 40
MAX_IMAGE_BYTES = 20 * 1024 * 1024
IMG_WIDTH = 150
IMG_HEIGHT = 200
CDN_HOST = re.compile(r"sns-na-i\d+\.xhscdn\.com", re.IGNORECASE)


def sheet_url(value: str) -> str:
    parsed = urlsplit(value)
    parts = [part for part in parsed.path.split("/") if part]
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise argparse.ArgumentTypeError("目标 URL 必须是无用户信息的 https URL")
    if "sheets" not in parts or parts.index("sheets") + 1 >= len(parts):
        raise argparse.ArgumentTypeError("目标 URL 路径必须包含 /sheets/<token>")
    return value


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="上传新增笔记图片并嵌入飞书普通表格")
    parser.add_argument("--input", required=True, type=Path, help="与文本写入相同的笔记 JSON")
    parser.add_argument("--url", required=True, type=sheet_url, help="目标表格 URL")
    parser.add_argument("--sheet-id", required=True, help="目标子表 ID")
    parser.add_argument("--manifest", required=True, type=Path, help="04 生成的 manifest JSON")
    parser.add_argument("--progress", required=True, type=Path, help="断点进度 JSON")
    parser.add_argument("--start-row", type=int, help="可选；必须与 manifest 的 START_ROW 一致")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="只读校验行映射并输出图片计划")
    mode.add_argument("--yes", action="store_true", help="使用 04 已完成写入的 manifest 正式执行")
    return parser.parse_args()


def spreadsheet_token(url: str) -> str:
    parts = [part for part in urlsplit(url).path.split("/") if part]
    return parts[parts.index("sheets") + 1]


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


def run_lark(cli: str, args: list[str], stdin: str | None = None, cwd: Path | None = None) -> dict[str, Any]:
    result = subprocess.run(
        [cli, *args], input=stdin, capture_output=True, text=True,
        cwd=str(cwd) if cwd else None, timeout=120,
    )
    if result.returncode != 0:
        raise RuntimeError(f"lark-cli 失败：{(result.stderr.strip() or '命令执行失败')[:300]}")
    payload = parse_json_output(result.stdout)
    if not payload.get("ok"):
        raise RuntimeError("lark-cli 返回 ok=false")
    return payload


def col_letter(index: int) -> str:
    result = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        result = chr(65 + remainder) + result
    return result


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


def extract_first_row(payload: dict[str, Any]) -> list[str]:
    data: Any = payload.get("data", payload)
    candidates: list[Any] = []
    if isinstance(data, dict):
        candidates.extend([
            data.get("values"), data.get("cells"), data.get("rows"),
            (data.get("valueRange") or {}).get("values") if isinstance(data.get("valueRange"), dict) else None,
            (data.get("value_range") or {}).get("values") if isinstance(data.get("value_range"), dict) else None,
        ])
    for candidate in candidates:
        if isinstance(candidate, list) and candidate:
            row = candidate[0]
            raw = row.get("values", row.get("cells", [])) if isinstance(row, dict) else row
            if isinstance(raw, list):
                return [normalize_cell(cell) for cell in raw]
    return []


def read_row_guard(cli: str, url: str, sheet_id: str, row: int, image_count: int) -> tuple[str, list[str]]:
    end_column = col_letter(5 + image_count) if image_count else "C"
    payload = run_lark(cli, [
        "sheets", "+cells-get", "--url", url, "--sheet-id", sheet_id,
        "--range", f"C{row}:{end_column}{row}", "--as", "user",
    ])
    values = extract_first_row(payload)
    return (values[0] if values else "", values[3:] if len(values) > 3 else [])


def validate_cdn_url(value: str) -> urllib.parse.SplitResult:
    parsed = urllib.parse.urlsplit(value)
    if (
        parsed.scheme != "https" or parsed.username or parsed.password
        or parsed.port not in (None, 443) or not CDN_HOST.fullmatch(parsed.hostname or "")
    ):
        raise ValueError("图片 URL 必须是受支持 CDN 的 https 地址")
    return parsed


def image_key(url: str) -> str | None:
    try:
        parsed = validate_cdn_url(url)
    except (ValueError, urllib.parse.PortValueError):
        return None
    path = re.sub(r"^/spectrum/", "/", parsed.path)
    return path or None


def sanitize_images(images: Any) -> list[str]:
    if not isinstance(images, list):
        return []
    clean: list[str] = []
    seen: set[str] = set()
    for value in images:
        if not isinstance(value, str):
            continue
        key = image_key(value)
        if key and key not in seen:
            seen.add(key)
            clean.append(value)
    return clean[:MAX_IMAGES_CAP]


def download_image(url: str, destination: Path) -> None:
    validate_cdn_url(url)
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=20) as response:
        validate_cdn_url(response.geturl())
        content_type = response.headers.get_content_type().lower()
        if not content_type.startswith("image/"):
            raise ValueError("响应 Content-Type 不是 image/*")
        content_length = response.headers.get("Content-Length")
        if content_length:
            try:
                if int(content_length) > MAX_IMAGE_BYTES:
                    raise ValueError("图片超过 20MB")
            except ValueError as exc:
                if str(exc) == "图片超过 20MB":
                    raise
        written = 0
        with destination.open("wb") as handle:
            while True:
                chunk = response.read(min(64 * 1024, MAX_IMAGE_BYTES + 1 - written))
                if not chunk:
                    break
                written += len(chunk)
                if written > MAX_IMAGE_BYTES:
                    raise ValueError("图片超过 20MB")
                handle.write(chunk)
        if written == 0:
            raise ValueError("图片响应为空")


def upload_media(cli: str, path: Path, name: str, token: str) -> str:
    result = run_lark(cli, [
        "api", "POST", "/open-apis/drive/v1/medias/upload_all", "--as", "user",
        "--data", json.dumps({
            "parent_type": "sheet_image", "parent_node": token,
            "file_name": name, "size": path.stat().st_size,
        }),
        "--file", f"file=./{path.name}",
    ], cwd=path.parent)
    file_token = result.get("data", {}).get("file_token")
    if not isinstance(file_token, str) or not file_token:
        raise RuntimeError("上传成功响应缺少 file_token")
    return file_token


def write_images(cli: str, url: str, sheet_id: str, row: int, tokens: list[str]) -> None:
    if not tokens:
        return
    cells = [[{
        "rich_text": [{
            "type": "embed-image", "text": f"配图{index}", "image_token": token,
            "image_name": f"img_{row}_{index}.jpg", "image_width": IMG_WIDTH,
            "image_height": IMG_HEIGHT,
        }]
    } for index, token in enumerate(tokens, start=1)]]
    end_column = col_letter(5 + len(tokens))
    run_lark(cli, [
        "sheets", "+cells-set", "--url", url, "--sheet-id", sheet_id,
        "--range", f"F{row}:{end_column}{row}", "--as", "user", "--cells", "-",
    ], stdin=json.dumps(cells, ensure_ascii=False))


def atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
        temporary = Path(handle.name)
    os.replace(temporary, path)


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def main() -> int:
    args = parse_args()
    raw = args.input.read_bytes()
    data_hash = hashlib.sha256(raw).hexdigest()
    notes = json.loads(raw.decode("utf-8"))
    manifest = load_json(args.manifest)
    if not isinstance(notes, list) or not all(isinstance(note, dict) for note in notes):
        raise ValueError("输入 JSON 顶层必须是对象数组")
    if not isinstance(manifest, dict):
        raise ValueError("manifest 格式无效")
    if args.yes and (manifest.get("mode") != "write" or manifest.get("status") != "completed"):
        raise SystemExit("正式 --yes 只接受 04 已完成写入的 mode=write、status=completed manifest")
    if args.dry_run and manifest.get("mode") not in ("dry-run", "write"):
        raise SystemExit("dry-run 只接受 04 生成的 manifest")

    target = manifest.get("target", {})
    token = spreadsheet_token(args.url)
    expected = {
        "spreadsheet_token": token,
        "sheet_id": args.sheet_id,
        "data_sha256": data_hash,
    }
    if target.get("spreadsheet_token") != token or target.get("sheet_id") != args.sheet_id:
        raise SystemExit("manifest 目标与本次目标不匹配")
    if manifest.get("data_sha256") != data_hash:
        raise SystemExit("manifest 数据哈希与输入文件不匹配")
    start_row = manifest.get("start_row")
    if not isinstance(start_row, int) or start_row < 2:
        raise SystemExit("manifest 缺少有效 start_row")
    if args.start_row is not None and args.start_row != start_row:
        raise SystemExit("--start-row 与 manifest 的 START_ROW 不一致")

    new_ids = manifest.get("new_note_ids", [])
    if not isinstance(new_ids, list) or not all(isinstance(value, str) for value in new_ids):
        raise SystemExit("manifest 的 new_note_ids 无效")
    by_id = {str(note.get("noteId") or ""): note for note in notes}
    if any(note_id not in by_id for note_id in new_ids):
        raise SystemExit("manifest 包含输入文件中不存在的 noteId")
    selected = [by_id[note_id] for note_id in new_ids]
    accounts = sorted({str(note.get("accountName") or "").strip() for note in notes})
    manifest_accounts = target.get("accounts")
    if len(accounts) != 1 or not accounts[0] or manifest_accounts != accounts:
        raise SystemExit("06 要求输入与 manifest 绑定同一个非空单账号")
    binding = {
        **expected,
        "accounts": accounts,
        "start_row": start_row,
        "new_note_ids": new_ids,
    }

    progress: dict[str, Any] = {"version": 1, "binding": binding, "notes": {}}
    if args.progress.exists():
        loaded = load_json(args.progress)
        if not isinstance(loaded, dict) or loaded.get("binding") != binding or not isinstance(loaded.get("notes"), dict):
            raise SystemExit("进度文件绑定与当前 spreadsheet/sheet/account/data/start row 不匹配")
        progress = loaded

    total_images = 0
    plans = []
    for offset, note in enumerate(selected):
        images = sanitize_images(note.get("images"))
        total_images += len(images)
        plans.append((str(note.get("noteId")), start_row + offset, images))
    print(f"计划处理：{len(plans)} 条新增笔记，{total_images} 张有效图片，START_ROW={start_row}")
    cli = find_lark_cli()
    if args.dry_run:
        for note_id, row, images in plans:
            actual_id, target_cells = read_row_guard(cli, args.url, args.sheet_id, row, len(images))
            if actual_id == note_id:
                print(f"行 {row}：noteId 映射匹配")
            elif manifest.get("mode") == "dry-run" and not actual_id:
                print(f"行 {row}：待 04 文本写入 noteId={note_id}")
            else:
                raise SystemExit(f"行 {row} 的 C 列 noteId 不匹配：期望 {note_id!r}，实际 {actual_id!r}")
            if any(target_cells):
                previous = progress["notes"].get(note_id, {})
                if previous.get("completed") is not True:
                    raise SystemExit(f"行 {row} 的目标图片列非空，且进度未证明本流程已完成；拒绝覆盖")
        print("DRY_RUN=1；已只读检查行映射，未下载、未上传、未写入表格、未修改进度")
        return 0

    with tempfile.TemporaryDirectory(prefix="xhs-images-") as directory:
        workdir = Path(directory)
        for note_index, (note_id, row, images) in enumerate(plans, start=1):
            keys = [image_key(url) for url in images]
            previous = progress["notes"].get(note_id, {})
            actual_id, target_cells = read_row_guard(cli, args.url, args.sheet_id, row, len(images))
            if actual_id != note_id:
                raise SystemExit(f"行 {row} 的 C 列 noteId 不匹配：期望 {note_id!r}，实际 {actual_id!r}")
            if any(target_cells) and previous.get("completed") is not True:
                raise SystemExit(f"行 {row} 的目标图片列非空，且进度未证明本流程已完成；拒绝覆盖")
            if previous.get("completed") is True and previous.get("row") == row and previous.get("image_keys") == keys:
                print(f"[{note_index}/{len(plans)}] 行 {row} 已完成，跳过")
                continue

            tokens = previous.get("tokens", []) if previous.get("image_keys") == keys else []
            if not isinstance(tokens, list):
                tokens = []
            tokens = [value if isinstance(value, str) and value else None for value in tokens[:len(images)]]
            tokens.extend([None] * (len(images) - len(tokens)))
            print(f"[{note_index}/{len(plans)}] 行 {row}：{len(images)} 张图片")
            for image_index, image_url in enumerate(images):
                if tokens[image_index]:
                    continue
                image_path = workdir / f"n{note_index}_i{image_index + 1}.img"
                try:
                    download_image(image_url, image_path)
                    tokens[image_index] = upload_media(cli, image_path, image_path.name, token)
                    print(f"  图片 {image_index + 1}/{len(images)} 上传成功")
                except Exception as exc:
                    print(f"  图片 {image_index + 1}/{len(images)} 失败：{exc}")
                finally:
                    image_path.unlink(missing_ok=True)
                progress["notes"][note_id] = {
                    "row": row, "image_keys": keys, "tokens": tokens, "completed": False,
                }
                atomic_json(args.progress, progress)
                time.sleep(0.5)

            successful_tokens = [value for value in tokens if isinstance(value, str) and value]
            all_uploaded = len(successful_tokens) == len(images)
            if not all_uploaded:
                progress["notes"][note_id] = {
                    "row": row, "image_keys": keys, "tokens": tokens, "completed": False,
                }
                atomic_json(args.progress, progress)
                print(f"  行 {row} 尚有图片失败，本轮不写入；续跑将重试")
                continue
            try:
                write_images(cli, args.url, args.sheet_id, row, successful_tokens)
            except Exception:
                progress["notes"][note_id] = {
                    "row": row, "image_keys": keys, "tokens": tokens, "completed": False,
                }
                atomic_json(args.progress, progress)
                raise
            progress["notes"][note_id] = {
                "row": row, "image_keys": keys, "tokens": tokens, "completed": True,
                "written_token_count": len(successful_tokens),
            }
            atomic_json(args.progress, progress)
            print(f"  行 {row} 写入成功：{len(successful_tokens)} 张")
            time.sleep(1)

    completed = sum(
        1 for note_id, row, images in plans
        if progress["notes"].get(note_id, {}).get("completed") is True
        and progress["notes"][note_id].get("row") == row
        and progress["notes"][note_id].get("image_keys") == [image_key(url) for url in images]
    )
    print(f"完成：{completed}/{len(plans)} 条笔记")
    return 0 if completed == len(plans) else 1


if __name__ == "__main__":
    raise SystemExit(main())
