# Changelog

## 0.12.1

- Support opt-in full eligible message batches, bounded parallel calls, per-attempt budget reservations and retries. Report sessions without eligible messages separately.
- Detach restored sub-agents from unavailable parents on standalone restore and reset the copy's workspace and session identity.

- Discover the current Windows Codex home and running WSL distribution homes automatically; on WSL also discover Windows user homes and include a custom current `CODEX_HOME`. `--local-only` limits discovery to the current local home, while repeated explicit `--source PATH` values override automatic discovery.
- Add `plan`/`create` source labels with `--device`, storage labels with `--environment windows|wsl|linux|macos|unknown`, `--distro`, and optional `--only-execution windows|wsl|linux|macos|posix|unknown` filtering. Infer execution environment separately from the recorded cwd; a POSIX path in a Windows home may be `posix`, while a path under an explicitly labeled WSL home is `wsl`.
- Add `archive sources` coverage reports and `--require-complete` to reject incomplete source coverage before sealing.
- Add provenance filters to `list` and `search`: `--device`, `--environment`, `--distro`, `--execution-environment`, `--project`, `--since` and `--until`.
- Add repeatable restore `--map-path FROM=TO` mappings alongside `--cwd`. Keep historical paths as provenance while using mappings and the selected cwd only for restore-time materialization.
- Preserve all origins when deduplicating identical thread ID plus content, and retain conflicting copies as separate `version-N` profiles. Source reports and provenance records expose device, storage environment, distro, execution environment, project and cwd, so archives, indexes, exports and reports must be handled as private data.

## 0.12.0

- Seal local JSONL or Zstandard rollouts with explicit source filters, estimates, resumable checkpoints and separate verified SQLite indexes. Keep reading earlier archives.
- Add lossless, balanced and aggressive modes, content-addressed previews, opt-in local documents and trusted Git mirror differences.
- Search message and tool evidence, inspect families and recover standalone conversations on Codex 0.179+. No background updates.
- Add opt-in, budgeted AI editions with source citations. Existing archives and original rollouts remain untouched.

## 0.11.0

- Present Codex History Archive as an explicit-only plugin. Keep the installation ID and classic profile commands.
- Add an optional `archive` dependency group and a disposable SQLite FTS5 index for existing sealed archives. No background sync, model calls or live-profile fallback in archive mode.
- Trace claims to source lines, preview compressed attachments, export normalized transcripts and review bounded conversations offline. Native restore defaults to a dry run.
- Separate the bilingual archive quick start from the classic profile guides.

## 0.10.3 - 2026-08-06

- Add a zero-model `freshness` contract that exposes runtime time, conservative source-observation cutoff, latest represented activity, version identity, and non-realtime/negative-inference policy.
- Add coverage-aware query envelopes and explicit current/historical intent. Suppress `outside` or unknown time-sensitive searches before FTS/embedding work, expose partial covered/uncovered intervals, and never present empty retrieval as evidence of inactivity.
- Apply independent freshness decisions to federated libraries and teach the read-only Skill to run a mandatory freshness gate before retrieval or present-tense claims.
- Preserve Windows stdio and multi-word arguments when handing CLI commands to a configured semantic Python runtime.
- Discover the user-scoped Codex desktop CLI before an inaccessible WindowsApps alias during native session restoration.
- Reuse generation-matched coverage watermarks for status and library listings, reducing large imported-library checks from minutes to seconds while retaining the full audit path.
- Respect explicitly supplied empty environment mappings in cross-platform data-home discovery and align runtime package versions.

## 0.10.2 - 2026-07-31

- Replace full-message deterministic Assets with one cleaned, atomic first-party claim per user event; strip injected environment/Goal/plugin context and keep Goal, tool, assistant, Core, Evidence, transcript, and Overview authority intact.
- Detect and migrate `deterministic-user-signal-v2` pollution in a rollback-safe, zero-summary repair path. Pure Asset repairs skip fact-block/Overview rewrites, update FTS incrementally, enforce protected-authority fingerprints, and report scope-density changes.
- Diversify broad retrieval across scopes after ranking and exact-content collapse so one recently active thread cannot monopolize the high-level context window; explicit scope queries retain their focused behavior.
- Stream logical digests in stable indexed order and rely on canonical content SHA commitments instead of reserializing already-hashed transcript text, eliminating multi-gigabyte temporary sorts during large-library audits.

## 0.10.1 - 2026-07-22

- Fence Codex History query commands, outputs, and pure retrieval synthesis from the model-promotion path while preserving first-party user statements and mixed turns with real execution evidence.
- Stop promoting assistant/tool payloads into deterministic Assets, cap user-signal Assets, and collapse exact same-tier search duplicates without deleting their source records or evidence.
- Add rollback-safe pollution audit/repair commands that remove legacy recursive Assets and dirty ledgers, rebuild affected summaries with explicit cost limits, recover from external-content FTS drift, and retain raw events, Evidence, and artifacts.
- Supersede imported noncanonical Overviews when a canonical model Overview advances so repeated incremental updates cannot leave multiple current top-level summaries.
- Estimate reducer, writer, and embedding repair costs together; preserve paid response-cache hits and require full SQLite, foreign-key, FTS, Evidence, artifact-closure, and pollution audits before promotion.
- Reject oversized legacy delta manifests before JSON parsing so malformed or pre-v2 packages cannot trigger multi-gigabyte memory allocation during verification.

## 0.10.0 - 2026-07-22

- Add disk-peak preflight, automatic active-plus-rollback build retention, explicit full-reference audit confirmation, checkpoint-assisted retry, and a durable per-attempt API usage ledger.
- Introduce streaming Delta v2 manifests with gzip JSONL artifact metadata, bounded-memory verification, honest manifest/payload sizes, and v1 read/apply compatibility.
- Parse safe append-only transcript suffixes from the previous byte/line/turn checkpoint while falling back to full thread hydration for incomplete turns, rewrites, or invariant failures.
- Package producer-computed authority rows and semantic index file deltas so receiving devices can apply high-quality knowledge with zero model calls; retain audited canonical rebuild fallback.
- Add chained v2 delta, semantic transfer, artifact-only, usage-ledger, retention, resource-preflight, and append-equivalence coverage.

## 0.8.0 - 2026-07-21

- Bind captured absolute-path documents back to their exact conversation events through artifact observations, while retaining inline image URI recovery.
- Add portable attachment cards with inline raster images, bounded text previews, in-browser PDF opening, and original-file downloads for Office, archive, and other document types.
- Add `--embed-attachments`, per-file and aggregate size limits, explicit missing/skipped states, and attachment-aware search and evidence exports.
- Store embedded binaries once per SHA-256 in conversation export v2 so repeated references do not duplicate base64 payloads.

## 0.7.0 - 2026-07-21

- Render user and assistant Markdown with offline GFM table support while retaining a one-click source view.
- Render fenced Mermaid diagrams offline in strict security mode, embedding the pinned runtime only when a selected range contains Mermaid.
- Sanitize rendered historical content with DOMPurify and keep tool, goal, internal-context, and raw evidence in literal source form.
- Bundle pinned Marked, DOMPurify, and Mermaid browser builds plus their licenses in plugin and Python package distributions.

## 0.6.1 - 2026-07-21

- Make the conversation evidence viewer and its selected-evidence HTML exports use a high-contrast light theme by default.
- Add a persistent light/dark theme toggle without changing exported evidence or requiring a knowledge-base rebuild.

## 0.6.0 - 2026-07-21

- Add exact conversation-range reconstruction from canonical snapshot byte offsets, with Codex dual-write deduplication and per-event provenance.
- Add thread/title/scope, turn-range, and timestamp selection with optional tool, goal, internal-context, raw-event, and embedded-image controls.
- Add a self-contained Codex-style offline HTML evidence viewer with search, role and time filters, progressive rendering, evidence selection, drag ordering, and HTML/Markdown/JSON export.
- Document original-conversation verification workflows in the read-only Skill and bilingual user guides.

## 0.5.2 - 2026-07-17

- Add policy-gated absolute-path artifact discovery with WSL/Windows alias normalization, extension and size limits, automatic self-ingestion exclusions, and SHA-256 deduplication.
- Add zero-model `library artifact-plan` and `library capture-artifacts` workflows with Event/Evidence-linked observations, copied SQLite candidates, closure audits, and atomic promotion.
- Capture normal Git repositories as verified `bundle --all` checkpoints, partial clones as network-free HEAD archives, and dirty tracked plus non-ignored-untracked worktrees as deterministic snapshots.
- Add artifact observations and repository checkpoints to the portable schema, logical audits, FTS, export manifests, and content-addressed storage.
- Make deltas transport complete artifact mapping metadata and converge artifact-only generations even when the transcript source generation is unchanged.
- Document safe capture policy, Git checkpoint behavior, artifact-only lifecycle, and cross-device incremental semantics in English and Chinese.

## 0.5.0 - 2026-07-16

- Replace hydrated incremental summary bypasses with generation-based model consolidation: DeepSeek reduces new fact blocks into append-only ledgers and Qwen updates only affected thread/family overviews.
- Treat extractive ingestion as an explicit `pending_model_consolidation` state and allow later model backfill even when source transcripts have not changed.
- Require exact reducer Record-ID coverage, evidence-linked writer claims, one bounded repair attempt, and atomic rollback on malformed or incomplete model output.
- Detect content changes inside an existing turn, preserve old ledgers, archive replaced overviews/assets in `knowledge_versions`, and refresh evidence rollups plus conservative relations.
- Restore copy-on-write incremental Chroma refresh, bound semantic candidate projections and batch sizes to provider limits, and add realistic embedding token/pricing estimates.
- Separate reducer, writer, embedding, and provider-cache costs; keep stable model-cache keys portable across generation deltas.
- Redefine equivalence around canonical source/evidence authority while reporting generation-specific model-layer differences separately.
- Add backlog recovery, coverage-gate rollback, semantic projection, and two-model pipeline tests plus updated bilingual operating guidance.

## 0.4.0 - 2026-07-15

- Add canonical normalized transcript snapshots with stable source identities, source inventories, coverage generations, and image externalization into the artifact CAS.
- Add one-time baseline plus ordered `export-delta`/`apply-delta` transport, including strict library and generation checks, changed-source reconstruction, artifact/cache differences, idempotence, rollback, and tamper verification.
- Add `hydrate-baseline` to preserve curated v2.1.1 knowledge while attaching complete canonical sources without model calls.
- Add `compact-storage` and snapshot-offset trace reconstruction to remove duplicate canonical payloads without losing evidence drill-down.
- Preserve curated scopes and relations during hydrated incremental updates, add only genuinely new evidence-backed facts, and leave semantic refresh explicit and budgeted.
- Make candidate semantic indexing copy-on-write so a failed build cannot mutate the active Chroma authority.
- Add portable source and artifact closure validation, real cross-device delta tests, and bilingual baseline/delta operating guidance.

## 0.3.1 - 2026-07-15

- Add database-to-CAS artifact closure audits with optional full SHA-256 verification.
- Add explicit `none`, `referenced`, and `all` artifact export policies and record closure in bundle manifests.
- Verify bundled artifact payloads against the SQLite `artifact_files` authority, while allowing explicitly query-only bundles.
- Add verified legacy artifact-pack adoption by external reference, copy, hard link, or automatic materialization.
- Resolve registered artifact sources in read-only artifact queries and preserve closure through export/import and merge workflows.
- Add portable history coverage watermarks with represented activity bounds, source observation times, build identity, logical digest, and an explicit legacy confidence marker.

## 0.3.0 - 2026-07-15

- Add stable device and library identities plus a catalog overlay for imported and generated profiles.
- Export and verify complete portable bundles containing SQLite, transcript chunks, artifact CAS, semantic indexes, and model-response caches.
- Import bundles with automatic profile naming, lineage-aware updates, preserved prior generations, display-time path remapping, and a shared content-addressed blob store.
- Add federated multi-profile search with exact knowledge deduplication and per-library provenance.
- Add non-destructive transcript merge and offline two-way convergence bundles with exact, longest-prefix, and deterministic event-union conflict handling.
- Add end-to-end tamper, Zip Slip, physical deduplication, idempotence, and convergence tests.

## 0.2.0 - 2026-07-15

- Make new profiles model-first with an explicit extractive fallback when configuration or an API key is missing.
- Add a recommended non-thinking DashScope DeepSeek V4 Flash preset with user-editable input, cached-input, and output pricing.
- Estimate model, embedding, cache, and storage costs from local transcript scale while excluding inline base64 payloads from model-token estimates.
- Report actual API usage, cost, response-cache hits, and managed disk usage after each completed build.
- Require an explicit cost ceiling before any planned paid build and reject invalid pricing or estimation configuration.

## 0.1.0 - 2026-07-15

- Initial portable, evidence-first full and incremental Codex History pipeline.
