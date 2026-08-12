#!/usr/bin/env python3
"""只读检查公开版 Skill 的本地环境和飞书授权。"""

import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit


def locate(name: str, env_name: str) -> str | None:
    configured = os.environ.get(env_name)
    candidate = os.path.expanduser(configured) if configured else shutil.which(name)
    return candidate if candidate and os.path.isfile(candidate) and os.access(candidate, os.X_OK) else None


def run(command: list[str], timeout: int = 30) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, timeout=timeout)


def main() -> int:
    parser = argparse.ArgumentParser(description="只读检查 ego-browser、lark-cli、配置和飞书用户授权")
    parser.add_argument("--config", type=Path, default=Path.home() / ".config/xhs-creator-notes-to-feishu/config.json")
    parser.add_argument("--skip-feishu", action="store_true", help="只检查本机命令和配置")
    args = parser.parse_args()
    failures: list[str] = []
    try:
        config = json.loads(args.config.read_text(encoding="utf-8"))
    except Exception as exc:
        raise SystemExit(f"FAIL config：{exc}")
    url = config.get("spreadsheet_url", "")
    parsed = urlsplit(url)
    parts = [part for part in parsed.path.split("/") if part]
    if parsed.scheme != "https" or "sheets" not in parts:
        failures.append("配置中的 spreadsheet_url 不是飞书普通表格 URL")
    run_root_value = config.get("run_root")
    if not isinstance(run_root_value, str) or not run_root_value.strip():
        failures.append("配置中的 run_root 不得为空")
        run_root = None
    else:
        run_root = Path(run_root_value).expanduser()
    try:
        if run_root is None:
            raise ValueError("run_root 为空")
        run_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        probe = run_root / ".doctor-write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        print(f"PASS run_root：{run_root}")
    except Exception as exc:
        failures.append(f"run_root 不可写：{exc}")
    ego = locate("ego-browser", "EGO_BROWSER")
    if ego:
        result = run([ego, "--version"])
        if result.returncode == 0:
            print(f"PASS ego-browser：{ego}")
        else:
            failures.append("ego-browser 可执行但版本检查失败；请先完成 ego lite GUI 初始化")
    else:
        failures.append("找不到 ego-browser；请安装 ego lite/CLI，或设置 EGO_BROWSER")
    lark = locate("lark-cli", "LARK_CLI")
    if lark:
        result = run([lark, "--version"])
        if result.returncode == 0:
            print(f"PASS lark-cli：{lark}")
        else:
            failures.append("lark-cli 可执行但版本检查失败")
    else:
        failures.append("找不到 lark-cli；请安装并加入 PATH，或设置 LARK_CLI")
    if not args.skip_feishu and lark and not failures:
        result = run([lark, "sheets", "+workbook-info", "--url", url, "--as", "user"], timeout=60)
        try:
            payload = json.loads(result.stdout.strip())
        except json.JSONDecodeError:
            payload = None
        ok = result.returncode == 0 and isinstance(payload, dict) and payload.get("ok") is True
        if ok:
            print("PASS 飞书用户授权与目标普通表格只读访问")
        else:
            failures.append("飞书只读检查失败；完成自建应用权限、版本发布、OAuth 用户授权和表格访问授权后重试")
    if failures:
        for failure in failures:
            print(f"FAIL {failure}")
        return 1
    print("DOCTOR_OK=1")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
