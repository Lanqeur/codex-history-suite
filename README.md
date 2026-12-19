# Codex History Archive

[English](README.md) | [简体中文](README.zh-CN.md)

**Look up an old decision, inspect its evidence, or reopen the conversation.** Codex History Archive searches a sealed local snapshot only when you ask. It does not replace Codex memory or tell you what is happening in a project today.

All three skills require explicit invocation. Searches never scan live sessions, run a background service or fall back to a live profile. Only explicit sealing scans local rollouts; model enrichment is a separate opt-in.

## Choose a starting point

| What you have | Where to start |
| --- | --- |
| An extracted lean archive with `records.json`, `records.jsonl.zst` and `checksums.json` | Index it below. No API key needed. |
| Raw Codex sessions | Run `archive plan`, then `archive create` for a new snapshot and index. |
| A classic profile or a baseline/delta ZIP | Use the [classic profile guide](docs/profiles.md). |
| An archive already indexed on this machine | Run `codex-history archive stats` or invoke `$codex-history`. |

This repository ships **no personal archive**. Neither creating a local snapshot nor reading an existing one needs an API key.

## Install and index

Use Python 3.11+ with SQLite FTS5 and the trigram tokenizer. From a terminal:

```sh
git clone https://github.com/Lanqeur/codex-history-suite.git
cd codex-history-suite
python -m pip install ".[archive]"
```

### Seal local sessions

Defaults to `sessions` and `archived_sessions` in `CODEX_HOME` or `~/.codex`. Both `.jsonl` and `.jsonl.zst` work. Apply the same optional `--source PATH`, `--thread PREFIX`, `--since` and `--until` to both commands. Dates select entire sessions by start time.

```sh
codex-history archive plan --compression aggressive
codex-history archive create --compression aggressive -o ../my-seal
codex-history archive --index ../my-seal.sqlite3 verify
codex-history archive --index ../my-seal.sqlite3 list
codex-history archive --index ../my-seal.sqlite3 search "Codex" --deep
```

Choose new destinations. Add `--resume` to the same create command after interruption. Creation leaves your default index unchanged. Pass `--index` on every query or set `CODEX_HISTORY_ARCHIVE_INDEX`. Only the archive directory needs to travel; rebuild the index after moving.

The default `balanced` and `aggressive` modes replace convertible inline images with deduplicated previews. **Original pixels are not recoverable** by default. Choose `lossless` for byte-exact JSONL. Review issues in `archive.json` and `records.json`; do not automatically delete sources. Offline output indexes messages and tool evidence without AI conclusions or local file capture. See [format and operations](docs/archive-format.md) for file allowlists, Git differences and capped model enrichment.

### Already sealed? Index only if missing or moved

```sh
codex-history archive index "/path/to/lean-archive"
codex-history archive stats
codex-history archive verify
```

Substitute your own path. On Windows you can use `py -3` for Python. To run from the checkout instead, install `zstandard` and replace `codex-history` with `python scripts/codex_history.py`.

Indexing checks the required inputs and creates a disposable SQLite file **outside** the archive. Reindex after moving it. For multiple archives, pass a different `--index` to every command, for example `codex-history archive --index ./project.sqlite3 index ./sealed`. Set `CODEX_HISTORY_ARCHIVE_INDEX` to select a default. Verification checks the reader inputs, SQLite integrity and replayed transcripts, not the authenticity of the publisher or the availability of external repositories.

## Optional Codex plugin

The display name changed. The installation ID remains `codex-history-suite`.

```sh
codex plugin marketplace add Lanqeur/codex-history-suite
codex plugin add codex-history-suite@codex-history-suite
```

Make sure the Python interpreter used by Codex also has `zstandard`. Start a new chat after reloading the plugin. Try these explicit requests:

- `$codex-history` Find the decision to change the release process and show the original messages.
- `$restore-codex-session` Preview restoring the selected session in a new thread.
- `$build-codex-history` Estimate my local snapshot first, then create an independent archive and index after confirmation.

## Follow a claim to its source

```sh
codex-history archive search "release process" --deep --limit 5
codex-history archive claims OVERVIEW_ID
codex-history archive trace RECORD_OR_EVIDENCE_ID
codex-history archive lines 4 20:26
```

Replace IDs, session numbers and line ranges with values from your results. Search requires every term in the body. It starts with higher-level records. Add `--deep` for detail or use `--tier`, `--profile` and `--scope`. Date filters require the record to fall entirely inside the requested interval. A date without a time is interpreted in UTC.

Check `latest_indexed_activity` per profile. It is the last represented activity, not a guarantee of full coverage. Only `knowledge_profiles` have searchable summaries. Use `list` and `conversation` for transcript-only versions. A missing match never proves something did not happen.

## Review, export or restore

```sh
codex-history archive list --limit 100
codex-history archive conversation 4 8 --turn-range 1:3 -o review.html
codex-history archive export 4 -o session.jsonl
codex-history archive files --session 4
codex-history archive documents "release"
codex-history archive preview ATTACHMENT_ID -o preview
codex-history archive restore 4 --cwd .
```

The offline viewer supports Markdown, tables, Mermaid and embedded WebP. Use a new output path. JSONL exports contain normalized records, not necessarily the original bytes. Document previews may contain only text and compressed images. New seals seek directly to the selected session. Older archives may require sequential replay.

**Restore is a dry run by default.** Check the version, size, target home and working directory. Only then repeat with `--apply` to create a separate thread through the local Codex app-server. This requires a compatible Codex CLI. Existing threads are not overwritten.

## Privacy and development

Keep the archive, index and exports private. They can contain prompts, credentials, paths, tool output and business documents. Review before sharing. See [security guidance](SECURITY.md) and [contributing](CONTRIBUTING.md).

Run `python -m pip install ".[dev]"` and `python -m pytest`. See `codex-history archive --help` for all archive commands.
