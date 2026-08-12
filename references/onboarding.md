# 新用户初始化与授权

## 1. 安装并初始化 ego lite

1. 从 WorkBuddy/ego lite 的官方分发入口安装适合当前系统的版本；不要使用第三方镜像。
2. 首次启动 GUI，完成应用要求的初始化，保持 ego lite 正在运行。
3. 确认 `ego-browser --version` 可执行；若命令不在 `PATH`，设置 `EGO_BROWSER` 为实际可执行文件。
4. 打开小红书创作服务平台，在 ego lite 中人工登录。不要把密码、验证码或 Cookie 写入配置、脚本或日志。
5. 打开笔记管理页，人工核对当前账号昵称；将核对后的名称作为详情采集脚本的 `ACCOUNT_NAME`。

## 2. 安装和授权 lark-cli

1. 按 lark-cli 当前官方安装说明安装，并确认 `lark-cli --version`；若不在 `PATH`，设置 `LARK_CLI`。
2. 在飞书开放平台创建企业自建应用。应用名称与图标不得冒充官方机构。
3. 仅申请本流程需要的普通表格读取/写入和云文档媒体上传权限，避免无关权限。
4. 按 lark-cli 的 OAuth 回调说明登记 redirect URI，创建并发布应用版本，使当前租户用户可用。
5. 使用 lark-cli 的官方登录/绑定命令完成用户身份 OAuth。App Secret 和用户 token 只交给官方 CLI 的凭证存储，不写入本 Skill 配置。
6. 创建或选择目标飞书普通表格（URL 必须包含 `/sheets/`），确保授权用户拥有访问权限。

> lark-cli 与 ego lite 的安装命令、下载入口和 OAuth 命令可能随版本变化。执行时先查阅对应项目的当前官方文档，不在 Skill 中猜测下载 URL 或固定版本命令。

## 3. 初始化本地配置

```bash
python3 scripts/00_setup.py \
  --url "https://your-tenant.feishu.cn/sheets/YOUR_TOKEN"
python3 scripts/00_doctor.py
```

配置默认写入 `~/.config/xhs-creator-notes-to-feishu/config.json`，运行数据默认写入 `~/.local/share/xhs-creator-notes-to-feishu/runs/`。两者均不应提交到 Git。

## 4. 首次执行闸门

按顺序完成：

```text
NEW → EGO_GUI_INIT → BROWSER_DOCTOR → XHS_LOGIN_WAIT → XHS_ACCOUNT_VERIFIED
→ LARK_INSTALL → APP_CONFIGURED → OAUTH_AUTHORIZED → SHEET_BOUND
→ CONFIG_SAVED → DRY_RUN_OK → CONFIRM_WRITE → RUNNING → VERIFY → DONE
```

任一步失败均停留在 `RECOVERABLE_ERROR`。保留当前运行目录，修复后续跑；不要通过清空表格、删除进度文件或重建子表绕过错误。

首次真实写入前必须：

1. `00_doctor.py` 返回 `DOCTOR_OK=1`。
2. `05_ensure_account_sheet.py --dry-run` 确认目标子表计划。
3. `04_write_text_to_feishu.py --dry-run` 生成并人工核对 manifest。
4. `06_upload_images.py --dry-run` 核对新增笔记数、起始行和图片数。
5. 获得用户明确确认后，才对需要创建/写入的命令使用 `--yes`。
