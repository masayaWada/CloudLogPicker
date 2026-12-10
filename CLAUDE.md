# CloudLogPicker — development instructions

## Authority and scope

Read `docs/01_requirements.md` and `docs/07_decisions_and_references.md` first; then read 02–06. The user-approved decisions in those files override proposed implementation details. Do not widen MVP scope silently. Treat unverified provider schemas/SDK options as validation tasks, not established facts.

- Windows 11 x64 local desktop EXE, no web server or central DB. Public GitHub/MIT.
- Six log types, auto/manual destination, one destination and one running job. AWS `aws login` + AssumeRole; Azure `az login` + explicit AzureCliCredential.
- Fixed buffer of one storage interval on both ends; RAW ZIP never filters or changes source bytes; merged output filters timestamps and preserves format/structure. No analytics, CSV conversion, arbitrary field filters, pricing features, telemetry or automatic update.
- Capacity preflight required; warn at >=1GB OR >=30min. Progress is bytes-based, with separate stages. Persistent queue, retry, resume; explicit cancel deletes workspace only.
- Never claim cloud log completeness or tamper-proof evidence. Keep failures and unknowns visible.

## Engineering rules

Use Python/PySide6 as baseline (pending packaging PoC), layered modules, dependency injection, typed DTOs, bounded concurrency, streaming I/O and SQLite migrations. Never perform cloud I/O on the GUI thread. Never embed account/tenant/role/profile identifiers from a real environment or secrets. Never disable TLS validation. Do not store cloud credentials independently. Do not send user logs/history/settings to an external service. Diagnostic events must be allowlisted and sanitized even at DEBUG. Use only synthetic fixtures. Do not run live cloud calls without explicit authorization. Treat source keys as untrusted; protect filesystem and ZIP entries. Preserve existing files on cancellation, name collision and update. Add tests for every requirement and failure mode. No silent data loss; no unmarked mock success in production.

## Working method

Start with repository inventory and plan, then implement milestones in `claude/handoff.md`. Record implementation choices and sources in a decision log. If a proposed detail is uncertain, verify with official docs and tests; ask the user only for a material scope change or release blocker. Keep changes reviewable. Report commands/tests actually run and limitations. Do not publish, tag a release or deploy to a real cloud without user instruction. Maintain Japanese and English UI resources and README. Do not commit generated runtime data or credentials.
