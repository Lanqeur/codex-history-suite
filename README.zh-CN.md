# Codex History Archive

[English](README.md) | [简体中文](README.zh-CN.md)

**查当时的决定，核对原始证据，或重新接续一段旧会话。** Codex History Archive 只在你明确要求时读取本地封存档案。日常记忆交给 Codex，项目现状以当前代码、文档和运行环境为准。

三个 Skill 都需要显式调用。查询不扫描当前会话，不常驻后台，也不回退到在线设备库。仅在你明确要求封存时扫描原始目录。模型增强是独立的可选操作。

## 从哪里开始

| 手头的数据 | 下一步 |
| --- | --- |
| 已解包的精简归档，包含 `records.json`、`records.jsonl.zst` 和 `checksums.json` | 按下文建立索引，无需 API Key。 |
| 本机原始 Codex 会话 | 先 `archive plan`，再 `archive create`，自动生成独立索引。 |
| 传统设备库、存量或增量 ZIP | 查看[传统设备库指南](docs/profiles.zh-CN.md)。 |
| 已在本机建好索引的归档 | 直接运行 `codex-history archive stats`，或显式调用 `$codex-history`。 |

本仓库**不附带个人档案**。从原始会话创建和读取旧精简包都不需要 API Key。

## 安装与建索引

需要 Python 3.11+，以及支持 FTS5 和 trigram 分词器的 SQLite。在终端运行：

```sh
git clone https://github.com/Lanqeur/codex-history-suite.git
cd codex-history-suite
python -m pip install ".[archive]"
```

### 从本机封存

默认自动发现当前 Windows Codex home 和正在运行的 WSL 发行版 home；在 WSL 中还会发现 Windows 用户 home，自定义 `CODEX_HOME` 也会作为当前 home 纳入。支持 `.jsonl`、`.jsonl.zst`。使用 `--local-only` 只扫描当前本地 home，或重复 `--source PATH` 显式指定来源；任何显式 `--source` 都会覆盖自动发现。可在两条命令中使用相同的 `--source`、`--thread ID前缀`、`--since` 和 `--until`。日期按会话开始时间筛选，保留整段会话。

规划或创建时用 `--device LABEL` 设置来源设备标签。`--environment windows|wsl|linux|macos|unknown` 设置存储标签，`--distro NAME` 可覆盖检测到的 WSL 发行版名称。这些标签是 provenance，不证明命令实际在哪里执行。执行环境会根据每个会话的工作目录单独推断：Windows home 下的 POSIX 路径可能是 `posix`，而显式标记为 WSL home 下的路径是 `wsl`。`--only-execution ENV` 可选地只保留推断执行环境为 `windows`、`wsl`、`linux`、`macos`、`posix` 或 `unknown` 的会话。

```sh
codex-history archive plan --compression aggressive
codex-history archive create --compression aggressive -o ../my-seal
codex-history archive --index ../my-seal.sqlite3 sources
codex-history archive --index ../my-seal.sqlite3 verify
codex-history archive --index ../my-seal.sqlite3 list
codex-history archive --index ../my-seal.sqlite3 search "Codex" --deep
```

`archive sources` 报告会列出发现、ready、missing、inaccessible 和 excluded 的位置、各来源的执行环境计数以及 `coverage_complete`。在 `plan` 或 `create` 加 `--require-complete` 会在覆盖不完整时拒绝创建，而不是封存部分来源。输出目录和索引必须是新路径。中断后在同一创建命令后加 `--resume`。新包不接管默认索引，单库查询可指定 `--index` 或设置 `CODEX_HISTORY_ARCHIVE_INDEX`，多库查询见下文。跨设备只需带归档目录，再建索引。

默认 `balanced` 和 `aggressive` 会用去重后的压缩预览替代可转换图片，**不能还原原图**。`lossless` 保留原始 JSONL 字节。请检查 `archive.json` 和 `records.json` 中的异常，不要自动删除来源。默认只索引消息和执行证据，不读取引用路径，不生成 AI 结论。附件白名单、Git 差异和限额模型增强见[格式与操作说明](docs/archive-format.md)。

### 已有精简包：仅在没有索引或移动后执行

```sh
codex-history archive index "/path/to/lean-archive"
codex-history archive stats
codex-history archive verify
```

将示例路径替换为自己的归档目录。Windows 可以用 `py -3` 代替 `python`。如果直接运行源码，安装 `zstandard` 后，把命令中的 `codex-history` 换成 `python scripts/codex_history.py`。

建索引时会检查必需的输入文件，在**归档目录外**创建可重建的 SQLite 文件。移动归档后需要重新索引。多份归档请为每份指定独立的数据库，建索引时指定 `--index`，例如 `codex-history archive --index ./project.sqlite3 index ./sealed`。也可以通过 `CODEX_HISTORY_ARCHIVE_INDEX` 指定默认索引。校验范围包括读取器需要的文件、SQLite 完整性和会话回放，不包括发布者身份或外部仓库是否仍可访问。

### 联合检索多份归档

可在数据目录（`CODEX_HISTORY_HOME`）下创建私有的 `archives.json`，例如
`{"home":"/data/home.sqlite3","work":"/data/work.sqlite3"}`，路径必须为绝对路径。
显式调用 `archive search` 或 `archive list` 时各库轮流返回结果，共用一个数量上限。
注意查看各库截止时间和 `partial` 缺失提示。编号只在库内有效，追溯时用
`archive --library work trace ID`。指定 `--index` 或设置默认
`CODEX_HISTORY_ARCHIVE_INDEX` 则只查单库。建索引仍需逐库指定 `--index`。

未指定单库时，请取消环境变量 `CODEX_HISTORY_ARCHIVE_INDEX`。显式 `--library` 和 `--index` 二选一，优先于环境变量。以下单库示例涉及编号、导出或恢复时，请在 `archive` 后加上命中结果对应的 `--library NAME`。

```sh
codex-history archive stats
codex-history archive search "发布" --limit 6
codex-history archive --library work trace RECORD_ID --profile PROFILE
codex-history archive --library work lines 4 20:26
```

联合检索按配置顺序轮流取结果，不跨库去重或按全局时间排序。单库搜索先按层级，再按记录结束时间倒序。模型摘要可能沿用整个会话或家族的时间范围。结果靠前不表示旧决定已被替代；判断演进时请核对原始消息及其时间。

## 可选的 Codex 插件

插件展示名已更新，安装标识仍是 `codex-history-suite`。

```sh
codex plugin marketplace add Lanqeur/codex-history-suite
codex plugin add codex-history-suite@codex-history-suite
```

确认 Codex 调用的 Python 环境也装有 `zstandard`。重新加载插件后新建会话，试试以下指令：

- `$codex-history` 查一下当初为什么改发布流程，给我看原始消息。
- `$restore-codex-session` 预演将选中的历史会话恢复为新会话。
- `$build-codex-history` 先估算本机封存体积，确认后创建独立归档和索引。

## 从结论追到原文

```sh
codex-history archive search "发布 流程" --deep --limit 5
codex-history archive claims OVERVIEW_ID
codex-history archive trace RECORD_OR_EVIDENCE_ID
codex-history archive lines 4 20:26
```

将示例中的 ID、会话序号和行号替换为上一步的查询结果。`list` 和 `search` 都支持 `--device`、`--environment`、`--distro`、`--execution-environment`、`--project`、`--since` 和 `--until`，用于按 provenance 和时间收窄结果。所有关键词都要命中正文，默认只查高层记录。加 `--deep` 查明细，也可通过 `--tier`、`--profile`、`--scope` 限定范围。时间筛选要求整条记录都落在指定区间内，只有日期时按 UTC 解释。

按库和版本查看 `latest_indexed_activity`。它是归档里最后一次已知活动的时间，不代表此前内容完整。联合检索时，用 `archive --library NAME stats` 查看该库的 `knowledge_profiles`，其中列出有可检索知识记录的版本。仅有原文的版本请通过 `list` 和 `conversation` 查阅。没有搜到，不能推断事情没有发生。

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

离线预览支持 Markdown、表格、Mermaid 和内嵌 WebP。请使用尚不存在的输出路径。JSONL 导出的是规范化记录，不保证与最初的文件逐字节相同。文档可能只保留文字和压缩预览。新包可直接定位会话，较早的共享字典归档可能需要顺序回放。

恢复时可重复使用 `--map-path FROM=TO` 将历史路径前缀映射到目标机器，或用 `--cwd PATH` 设置恢复线程的活动工作目录。路径映射和活动工作目录只是恢复时设置，记录中的历史 cwd 仍作为 provenance。线程 ID 和内容完全相同的副本会去重，但保留全部来源；同一线程的不同内容会保存为独立的 `version-N` profile。

**恢复默认只预演。** 核对版本、大小、目标 Codex 目录、路径映射和工作目录后，再加 `--apply` 通过本地 Codex app-server 创建独立会话。此操作需要兼容的 Codex CLI，不会覆盖已有会话。

## 隐私与开发

归档、索引和导出结果都应妥善保管。Provenance 还包含设备和环境标签、发行版、来源根目录、推断执行环境、项目名和历史 cwd，以及提示词、凭据、工具输出和业务文档，分享前请先审阅这些字段。参见[安全说明](SECURITY.md)和[贡献指南](CONTRIBUTING.md)。

运行 `python -m pip install ".[dev]"` 和 `python -m pytest` 进行开发测试。完整命令见 `codex-history archive --help`。
