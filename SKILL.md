---
name: xhs-creator-notes-to-feishu
version: 1.0.0
description: This skill should be used when exporting authorized image-and-text notes from the Xiaohongshu Creator Service Platform to a Feishu/Lark standard spreadsheet with embedded images, or when setting up, diagnosing, dry-running, resuming, or verifying that workflow. It uses ego-browser for read-only browser extraction and lark-cli for standard Sheets operations; it never uses bitable.
metadata:
  requires:
    bins:
      - ego-browser
      - lark-cli
      - python3
agent_created: true
---

# 小红书创作平台笔记同步到飞书普通表格

仅处理用户有权访问的账号与文档。通过 ego-browser 使用用户人工登录态只读采集，通过 `lark-cli --as user` 写入飞书普通表格。禁止修改、保存、发布、删除小红书笔记；禁止使用 bitable 或 MCP 写飞书。

## 强制安全边界

- 要求用户在 ego lite 中人工登录；不得收集、记录或导出密码、验证码、Cookie。
- 只在单个 task space 的单标签页内导航，不点击保存、发布、删除、权限、置顶等操作。
- 不调用需要伪造签名的私有 API，不承诺绕过平台安全机制；保持低频、可中止的页面读取。
- 不保存 App Secret 或 OAuth token。授权由 lark-cli 官方凭证存储管理。
- 普通增量追加不创建备份 Sheet；禁止清空、插列或覆盖已有行。
- 创建子表或正式写入必须先 dry-run，并在用户明确确认后传入 `--yes`。
- 高风险维护操作（覆盖、删除、迁移、清理旧图）不属于默认同步流程；另行制定预览、临时备份、确认和核验方案。

## 首次初始化

先读取 `references/onboarding.md`，按状态机完成 ego lite 初始化、小红书人工登录、lark-cli 安装、飞书自建应用权限与 OAuth、目标普通表格绑定。

初始化非敏感配置并执行只读诊断：

```bash
python3 scripts/00_setup.py --url "<FEISHU_SHEETS_URL>"
python3 scripts/00_doctor.py
```

若 CLI 不在 PATH，分别设置 `EGO_BROWSER`、`LARK_CLI`。不得硬编码机器路径。

## 每次运行

### 1. 建立独立运行目录

在配置的 `run_root` 下创建本次 UUID/时间戳目录，至少包含：

```text
note-list.json
notes.json
sync.manifest.json
upload.progress.json
notes.md
```

不得使用共享的固定 `/tmp/xhs_*` 文件；不得将运行数据提交到 Git。

### 2. 核对账号与日期

要求用户确认：

1. 当前 ego lite 已登录的账号名称。
2. 起止日期（`YYYY-MM-DD`，可留空一端）。
3. 目标飞书普通表格 URL。

在笔记管理页人工/只读核对账号后，将明确的账号名称传给详情脚本。禁止使用“未知账号”。

### 3. 采集笔记列表

```bash
bash scripts/01_extract_note_list.sh \
  "<TASK_SPACE>" "<RUN_DIR>/note-list.json" "<START_DATE>" "<END_DATE>"
```

脚本滚动 `.content`，从 `.note-card` 提取 `noteId`、标题、日期并升序保存。未登录时交还 task space，等待用户完成登录后重跑。已有输出默认拒绝覆盖；只有用户确认重采集后才设置 `XHS_FORCE=1`。

### 4. 分批采集详情

```bash
bash scripts/02_extract_note_details.sh \
  "<TASK_SPACE>" 5 "<ACCOUNT_NAME>" \
  "<RUN_DIR>/note-list.json" "<RUN_DIR>/notes.json"
```

重复执行直至全部 noteId 完成。脚本按 noteId 断点续传，并使用 `notes.json.meta.json` 绑定账号、输入 SHA256 与 task space；已有结果绑定不一致或 noteId 不属于当前输入时拒绝续跑。失败项不记为成功，后续重试。保持单标签页导航和每篇间隔。配图只接受 `sns-na-i*.xhscdn.com`，排除小图，并按忽略 `/spectrum/` 差异的 CDN 对象路径去重。

### 5. 生成本地 Markdown（可选）

```bash
python3 scripts/03_generate_markdown.py \
  --input "<RUN_DIR>/notes.json" --output "<RUN_DIR>/notes.md"
```

### 6. 解析目标子表

先预览：

```bash
python3 scripts/05_ensure_account_sheet.py \
  --input "<RUN_DIR>/notes.json" --url "<FEISHU_SHEETS_URL>" --dry-run
```

若需新建子表，向用户展示名称和目标工作簿；确认后改用 `--yes`。若已存在，直接复用脚本输出的 `SHEET_ID`。

### 7. 文本同步 dry-run

```bash
python3 scripts/04_write_text_to_feishu.py \
  --input "<RUN_DIR>/notes.json" --url "<FEISHU_SHEETS_URL>" \
  --sheet-id "<SHEET_ID>" --manifest "<RUN_DIR>/sync.manifest.json" --dry-run
```

核对新增 noteId、`START_ROW`、`END_ROW`、账号和目标子表。dry-run manifest 即确认计划；正式 `--yes` 只读取该计划，并在写前重新读取受限的 `A:AS` 范围，要求表头、existing IDs 与 start row 完全一致。只允许非空单账号、空表初始化或表尾追加；计划缺失、状态不符或表格变化时立即停止。

### 8. 图片同步 dry-run

```bash
python3 scripts/06_upload_images.py \
  --input "<RUN_DIR>/notes.json" --url "<FEISHU_SHEETS_URL>" \
  --sheet-id "<SHEET_ID>" --manifest "<RUN_DIR>/sync.manifest.json" \
  --progress "<RUN_DIR>/upload.progress.json" --dry-run
```

确认图片总数与文本追加范围一致。进度绑定工作簿、子表、账号、数据哈希、起始行和新增 noteId，绑定不一致时禁止复用。

### 9. 明确确认后正式写入

先执行文本追加：

```bash
python3 scripts/04_write_text_to_feishu.py \
  --input "<RUN_DIR>/notes.json" --url "<FEISHU_SHEETS_URL>" \
  --sheet-id "<SHEET_ID>" --manifest "<RUN_DIR>/sync.manifest.json" --yes
```

再使用该次 manifest 执行图片上传：

```bash
python3 scripts/06_upload_images.py \
  --input "<RUN_DIR>/notes.json" --url "<FEISHU_SHEETS_URL>" \
  --sheet-id "<SHEET_ID>" --manifest "<RUN_DIR>/sync.manifest.json" \
  --progress "<RUN_DIR>/upload.progress.json" --yes
```

图片下载仅允许受支持 CDN 的 HTTPS URL，要求 `image/*` MIME，单文件最多 20MB。正式图片写入只接受 04 已完成写入的 manifest，并在每行处理前读取 C 列核对 noteId、检查目标图片列；目标非空且进度未证明本流程已完成时拒绝覆盖。任一图片失败时该笔记不写图片单元格、保持未完成且最终返回非 0，续跑只重试失败项。

### 10. 核验与结束

- 只读检查新增行的账号、标题、noteId、日期、正文与图片数量。
- 确认没有创建意外备份或额外子表。
- 成功后完成 task space；保留 manifest 作为本次审计记录，按用户数据保留策略清理本地图片/进度。
- 失败时保留运行目录，修复根因后原命令续跑；不得清空表格或删除进度来掩盖错误。

## 表格结构

| 列 | 内容 |
|---|---|
| A | 账号名称 |
| B | 标题 |
| C | 笔记ID |
| D | 发布日期 |
| E | 正文 |
| F 起 | 配图，一图一格，最多 40 张 |

## 资源索引

- `references/onboarding.md`：安装、登录、飞书应用与 OAuth、首次执行闸门。
- `config.example.json`：不含凭证的配置模板。
- `scripts/00_setup.py`：生成私有本地配置。
- `scripts/00_doctor.py`：只读环境与授权检查。
- `scripts/01_extract_note_list.sh`：列表采集。
- `scripts/02_extract_note_details.sh`：详情采集与断点续传。
- `scripts/03_generate_markdown.py`：本地 Markdown。
- `scripts/05_ensure_account_sheet.py`：复用或经确认创建账号子表。
- `scripts/04_write_text_to_feishu.py`：安全增量文本同步与 manifest。
- `scripts/06_upload_images.py`：受限下载、媒体上传和图片断点续传。
