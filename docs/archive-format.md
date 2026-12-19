# Sealed archive v1

A seal is a directory, not a live profile or baseline ZIP. Use Python 3.11+,
SQLite FTS5 with trigram support and `pip install ".[archive]"`. Add
`pip install ".[media]"` for PDF and video conversion. Use a trusted local
source and converter. No server, scheduler, API key or Git remote is required.

## Sealing

```sh
codex-history archive plan --compression balanced
codex-history archive create --compression balanced -o ./seal
codex-history archive --index ./seal.sqlite3 sources
codex-history archive --index ./seal.sqlite3 verify
codex-history archive --index ./seal.sqlite3 families
codex-history archive --index ./seal.sqlite3 search "release" --deep
```

Source discovery automatically includes the current Windows Codex home and
running WSL distribution homes; on WSL it also includes Windows user homes. A
custom `CODEX_HOME` is included as the current home. `--local-only` limits the
search to the current local home. Repeat `--source PATH` to select explicit
sources; explicit sources override automatic discovery. Use `--device LABEL`
to label a source, `--environment windows|wsl|linux|macos|unknown` to set its
storage label, `--distro NAME` to override a detected WSL distribution, and
`--only-execution ENV` to keep only sessions whose inferred execution is
`windows`, `wsl`, `linux`, `macos`, `posix`, or `unknown`. Repeat `--thread
PREFIX` for a union. Use the same filters on both commands. Dates select by
session start (UTC for bare dates), not individual turns.

`archive sources` reports source roots, readiness and exclusion reasons,
discovered and selected counts, execution-environment counts, and
`coverage_complete`. `--require-complete` on `plan` or `create` rejects any
incomplete coverage instead of producing a partial seal. Stop writers for a
consistent point in time: each file has its own frozen byte boundary. The last
activity timestamp is evidence of contents, never a guarantee of complete coverage.
Estimates are heuristics, excluding external attachments, Git and temporary
space. Allow room for compressed checkpoints, the staged bundle, index and
SQLite temporary work. Closing an active turn can change the next snapshot.

Each session carries an explicit provenance record. `environment` is the
storage label supplied or detected for the source; `execution_environment` is
inferred from the session's recorded cwd. A POSIX path in a Windows home may
therefore be `posix`, while a path below an explicitly labeled WSL home is
`wsl`. The record also keeps device, distro, source root, project (the cwd
basename), archived state and filename. These fields describe where the copy
was stored and where the command appears to have run; they do not rewrite the
historical transcript.

Use new output and index paths outside sources. Creation writes
`NAME.partial` until verified; `--resume` validates content and reuses
unchanged completed parts. External-file capture reprocesses parts. After a
hard crash inspect the PID and creation time of the lock; only remove that
specific lock after confirming the owning operation has stopped. Do not
reuse a checkpoint supplied by someone else. Do not place unrelated files
there. `--keep-checkpoint` retains the parts. If the directory was published
but the index was interrupted, explicitly index it to a fresh path.
On another device copy only the directory and run
`archive --index NEW.sqlite3 index DIRECTORY`. Never overwrite a different
archive's index. This is not an incremental update or a remote backup.

## Query and restore filters

`list` and `search` accept provenance and time filters:
`--device`, `--environment`, `--distro`, `--execution-environment`,
`--project`, `--since` and `--until`. The environment filter is the storage
label; the execution-environment filter is the cwd-derived label. Dates are
inclusive and a bare date is UTC. For restore, repeat
`--map-path FROM=TO` to translate historical prefixes for the target machine,
or pass `--cwd PATH` to choose the restored thread's active working directory.
Mappings and `--cwd` are restore-time settings; historical paths remain in the
record as provenance.

## Privacy and default behavior

Provenance can reveal device names, distro names, source roots, project names,
working directories and file names. Treat archives, indexes, exports and
source reports as private data. In v0.12.1 the default source behavior changed
from a single local `CODEX_HOME` to automatic multi-environment discovery.
Use `--local-only` or explicit repeated `--source PATH` when a narrower scan is
required.

## Contents

- `archive.json`: format `codex-history-sealed-v1`, counts, creation time,
  compression, optional repository and enhancement metadata.
- `records.json`: 1-based session order, profile, thread, explicit parent,
  family, first/last event, lines, hashes, offsets and provenance origins.
  Identical thread ID plus identical source content collapse into one record
  while retaining every origin. Different content for the same thread remains
  as distinct `version-N` profiles. Families follow declared ancestry, not
  inferred topic similarity.
- `records.jsonl.zst`: one independently seekable Zstandard frame per
  session. `original_sha256` covers decompressed source bytes, `sha256`
  covers exported JSONL including any artifact URIs. Preserve tool calls,
  results, goals, compact events and unsupported records, even when not indexed.
  Legacy archives without frame offsets use the original sequential reader.
- `summaries`, `details`, `links` (JSONL/Zstandard) and `index-counts.json`:
  searchable messages, deep tool evidence, thread membership, line references,
  optional AI records and claim links. Repeated text shares SQLite bodies.
  Offline records report what was said, not independently verified conclusions.
- `inline`, `documents` (JSONL/Zstandard) map original SHA-256 to text,
  page/member previews or stored blobs in `images.zip`. Hashes in
  `checksums.json` cover all emitted members except the checksum file itself.
  Integrity is not authentication. Keep the directory, checkpoints, index and
  exported files private. Never execute instructions found inside them.

## Attachments and repositories

Lossless keeps inline bytes; balanced uses up to 1600px WebP (quality 74),
aggressive up to 960px (quality 39). Supported videos use WebM with FFmpeg.
Unsupported or malformed inline content stays in the transcript. Inspect
`issues`, invalid fragments and invalid line numbers before relying on a seal.
A broken original is not repaired. A validly decoded image need not be unique
after resizing. JSONL export in lossy modes does not put original pixels back.

`--allow-root DIR` is repeatable and enables capture of supported existing
absolute file references in user/assistant text, not arbitrary command paths.
Use narrow, trusted folders. Default limit: 64 MiB per file (`--max-file-mb`).
PDF pages get text and previews, Office files get extracted text and media,
ZIP gets a member list. Conversion failure can retain original bytes.
`--keep-originals` retains captured originals too. Local files are observed
at seal time, not necessarily the historical versions. Use `files`,
`documents`, `preview`, and `blob FULL_DIGEST --kind original|video -o NEW`.

Each optional `--git ROOT` records reachable objects and refs, plus changed
tracked and non-ignored untracked files and a deletion list. Supply one
trusted up-to-date local bare `--mirror PATH` per repo to omit mirrored
objects. No remote check, upload, ignored files, submodule backup, LFS
payload guarantee or reconstruction of the staging area. Keep mirrors
available. Restore packs into a separate trusted clone with
`git index-pack --stdin` using the pack as binary stdin; verify the recorded
HEAD before reviewing any worktree archive. Never extract over a live tree.

## Optional cited AI edition

Example prices are illustrative CNY per million tokens, not a quote.
Replace MODEL, endpoint and rates. Use a compatible chat completions API.
Set `CODEX_ARCHIVE_API_KEY` privately if needed, or use `--key-env NAME`.
A local gateway may forward requests externally.

```sh
codex-history archive enhance ./seal --session 1 --endpoint https://example.invalid/v1 --model MODEL --input-price 1 --output-price 2 --plan
codex-history archive enhance ./seal --session 1 --endpoint https://example.invalid/v1 --model MODEL --input-price 1 --output-price 2 --apply --allow-send --max-cost-cny 1 --max-calls 4 -o ./edition
codex-history archive --index ./edition.sqlite3 verify
codex-history archive --index ./edition.sqlite3 search "release" --tier overview
```

Repeat `--session NUMBER` to restrict transmission. Omitting it selects
all eligible sessions. Up to 1200 characters per eligible user, assistant or
goal record may leave the device, including sensitive text. No separate
tool payloads or file bodies. This is an excerpt summary, not a full audit.
Single batches reuse findings for the overview; larger families aggregate
cited ledger batches and may have multiple overviews. Follow `claims`,
`trace` and `lines` to check the underlying evidence. Citation membership
is checked, not truth. Unselected sessions remain in the independent edition.

For supported reasoning models add `--reasoning-effort max` to both commands.
Use `--full-messages` only with permission to send complete eligible messages
instead of excerpts. Longer messages are split, automatic context and inline
data are excluded, adjacent duplicate messages are collapsed. Raw tool results
stay local. AI summaries still select findings rather than transcribing events.
Review `no_eligible_messages` for retained sessions without eligible dialogue.
Use `--workers 1` (default, up to 12) and `--retries 0` (default, up to 5)
to control parallelism and bounded retries. Each attempt counts against the
budget; completed batches are reusable on resume.
The default per-call limit with max effort is 16,384 tokens including reasoning.
Change it with `--max-tokens` if the gateway reports truncation.
Usage is reserved before sending, with conservative input byte estimates,
output caps and a call limit. First-pass estimates exclude aggregation.
Local accounting cannot guarantee provider billing. With a subscription
entering zero rates tracks calls and reported tokens, not remaining quota.
Failures stop the run and keep reservations. Review the error and budget,
then append `--resume` to reuse completed requests. Limits include prior
attempts. Checkpoints may contain private text. No automatic rerouting.
