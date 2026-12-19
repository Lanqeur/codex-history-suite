# Codex History Archive

[English](README.md) | [简体中文](README.zh-CN.md)

**查当时的决定，核对原始证据，或重新接续一段旧会话。** Codex History Archive 只在你明确要求时读取本地封存档案。日常记忆交给 Codex，项目现状以当前代码、文档和运行环境为准。

三个 Skill 都需要显式调用。归档命令不会扫描当前会话、常驻后台、调用模型或向量 API，也不会自动切换到在线知识库。

## 从哪里开始

| 手头的数据 | 下一步 |
| --- | --- |
| 已解包的精简归档，包含 `records.json`、`records.jsonl.zst` 和 `checksums.json` | 按下文建立索引，无需 API Key。 |
| 原始 Codex 会话目录、传统设备库、存量或增量 ZIP | 查看[传统设备库指南](docs/profiles.zh-CN.md)。其中的模型和同步功能与归档模式相互独立。 |
| 已在本机建好索引的归档 | 直接运行 `codex-history archive stats`，或显式调用 `$codex-history`。 |

本仓库提供读取器和工具，**不附带任何个人档案**。传统构建器不会生成这种精简包。`archive index` 需要已有的完整精简归档目录，不能直接读取任意 ZIP 或 JSONL 文件。

## 安装与建索引

需要 Python 3.11+，以及支持 FTS5 和 trigram 分词器的 SQLite。在终端运行：

```sh
git clone https://github.com/Lanqeur/codex-history-suite.git
cd codex-history-suite
python -m pip install ".[archive]"
codex-history archive index "/path/to/lean-archive"
codex-history archive stats
codex-history archive verify
```

将示例路径替换为自己的归档目录。Windows 可以用 `py -3` 代替 `python`。如果直接运行源码，安装 `zstandard` 后，把命令中的 `codex-history` 换成 `python scripts/codex_history.py`。

建索引时会检查必需的输入文件，在**归档目录外**创建可重建的 SQLite 文件。移动归档后需要重新索引。多份归档请为每份指定独立的数据库，每次调用都带上 `--index`，例如 `codex-history archive --index ./project.sqlite3 index ./sealed`。也可以通过 `CODEX_HISTORY_ARCHIVE_INDEX` 指定默认索引。校验范围包括读取器需要的文件、SQLite 完整性和会话回放，不包括发布者身份或外部仓库是否仍可访问。

## 可选的 Codex 插件

插件展示名已更新，安装标识仍是 `codex-history-suite`。

```sh
codex plugin marketplace add Lanqeur/codex-history-suite
codex plugin add codex-history-suite@codex-history-suite
```

确认 Codex 调用的 Python 环境也装有 `zstandard`。重新加载插件后新建会话，试试以下指令：

- `$codex-history` 查一下当初为什么改发布流程，给我看原始消息。
- `$restore-codex-session` 预演将选中的历史会话恢复为新会话。
- `$build-codex-history` 给已有精简归档建立索引，不构建在线设备库。

## 从结论追到原文

```sh
codex-history archive search "发布 流程" --deep --limit 5
codex-history archive claims OVERVIEW_ID
codex-history archive trace RECORD_OR_EVIDENCE_ID
codex-history archive lines 4 20:26
```

将示例中的 ID、会话序号和行号替换为上一步的查询结果。所有关键词都要命中正文，默认只查高层记录。加 `--deep` 查明细，也可通过 `--tier`、`--profile`、`--scope` 限定范围。时间筛选要求整条记录都落在指定区间内，只有日期时按 UTC 解释。

请分组看 `latest_indexed_activity`。它表示归档中最后一次已知活动，不代表此前内容完整。只有 `knowledge_profiles` 中的版本有可检索的摘要。仅有原文的版本请通过 `list` 和 `conversation` 查阅。没有搜到，不能推断事情没有发生。

## 查阅、导出与接续

```sh
codex-history archive list --limit 100
codex-history archive conversation 4 8 --turn-range 1:3 -o review.html
codex-history archive export 4 -o session.jsonl
codex-history archive files --session 4
codex-history archive documents "发布"
codex-history archive preview ATTACHMENT_ID -o preview
codex-history archive restore 4 --cwd .
```

离线预览支持 Markdown、表格、Mermaid 和内嵌 WebP。请使用尚不存在的输出路径。JSONL 导出的是规范化记录，不保证与最初的文件逐字节相同。文档可能只保留文字和压缩预览。会话之间共用压缩字典，靠后的会话需要更长的回放时间。

**恢复默认只预演。** 核对版本、大小、目标 Codex 目录和工作目录后，再加 `--apply` 通过本地 Codex app-server 创建独立会话。此操作需要兼容的 Codex CLI，不会覆盖已有会话。

## 隐私与开发

归档、索引和导出结果都应妥善保管。它们可能包含提示词、凭据、路径、工具输出和业务文档，分享前请先审阅。参见[安全说明](SECURITY.md)和[贡献指南](CONTRIBUTING.md)。

运行 `python -m pip install ".[dev]"` 和 `python -m pytest` 进行开发测试。完整命令见 `codex-history archive --help`。
