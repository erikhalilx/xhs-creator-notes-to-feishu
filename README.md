# xhs-creator-notes-to-feishu

一款面向 WorkBuddy 的小红书笔记归档 Skill，适用于将本人或授权账号的图文笔记自动采集并增量同步至飞书表格。通过创作后台人工登录、低频只读采集，降低爬虫式访问触发平台风控的风险。主要支持 macOS/Linux 环境。

将本人或已获授权的小红书创作服务平台图文笔记，以只读方式采集到本地，并增量同步到飞书/Lark **普通表格（Sheets，不是 Bitable）**。

> 当前版本主要面向 **WorkBuddy Agent** 设计和验证。`SKILL.md`、工具调用约束、ego-browser task space 交接及执行确认流程均以 WorkBuddy 为主要运行环境；其他 Agent 可参考脚本使用，但尚未完成同等程度的兼容性验证。

## 为什么使用小红书创作服务平台

本项目从小红书创作服务平台的笔记管理页和编辑页进行只读采集，而不是尝试调用需要额外签名的私有接口。该方式在风控预防方面有以下优势：

- 使用账号所有者在 ego lite 中完成的人工登录和真实会话，不收集或伪造登录凭证、Cookie 及接口签名。
- 访问范围限定在账号本身可见的创作后台页面，不绕过访问控制。
- 单 task space、单标签页顺序导航，避免短时间创建大量页面或并发请求。
- 分批采集、固定间隔、逐篇落盘，可随时暂停并从断点继续，避免失败后高频重复访问。
- 只读取 DOM，不点击保存、发布、删除、置顶或权限设置等写操作，降低误操作和异常行为风险。

这些措施旨在减少异常访问特征和误操作风险，并不保证平台永不触发验证或限制。使用者仍需遵守小红书平台规则，在出现验证码、登录失效、页面限制或其他安全提示时立即暂停并人工处理，不得尝试绕过。

## 能力与默认安全策略

- ego-browser 单 task space、单标签页、人工登录、只读采集。
- 采集标题、正文、笔记 ID、发布日期和真实笔记配图。
- 过滤 UI、广告和表情资源；按 CDN 对象路径去重。
- lark-cli 用户身份 OAuth；不在仓库保存 App Secret、token、Cookie。
- 先 doctor、再 dry-run、再明确确认写入。
- 仅允许空表初始化或表尾增量追加，不清空、不插列、不覆盖旧行。
- manifest 和严格绑定的进度文件支持可审计续跑。

## 快速开始

1. 阅读 [`references/onboarding.md`](references/onboarding.md)，完成 ego lite、ego-browser、lark-cli、飞书自建应用和 OAuth 初始化。
2. 创建配置：

```bash
python3 scripts/00_setup.py --url "https://your-tenant.feishu.cn/sheets/YOUR_TOKEN"
```

3. 运行只读诊断：

```bash
python3 scripts/00_doctor.py
```

4. 按 [`SKILL.md`](SKILL.md) 的每次运行流程采集、dry-run、确认并同步。

## 隐私与脱敏

仓库不得包含真实笔记 JSON、正文、图片、账号名、笔记 ID、飞书表格 URL/token、sheet ID、App ID、App Secret、OAuth token、Cookie、本机绝对路径、运行 manifest 或进度文件。`.gitignore` 已覆盖常见运行产物，但发布前仍须人工审计 Git 暂存区。

## 主要支持环境

- **Agent：WorkBuddy（当前主要支持并完成实际流程验证）**
- Python 3.10+
- ego lite / ego-browser
- lark-cli
- 当前脚本主要面向 macOS/Linux shell 环境；Windows 可通过兼容的 Bash 环境运行两个 `.sh` 采集脚本，但尚未完成完整验证。

## 发布前检查

```bash
bash -n scripts/01_extract_note_list.sh
bash -n scripts/02_extract_note_details.sh
python3 -m py_compile scripts/*.py
```

随后搜索并确认不存在私人标识或凭证，再使用 WorkBuddy 的 Skill 打包验证工具打包。

## 使用边界

仅用于用户有权访问和导出的账号、笔记及飞书文档。遵守平台条款、访问控制和适用法律。不得用于未授权账号、凭证窃取、绕过访问控制或大规模采集。
