# Changelog

## 0.2.0 — 2027-01-01
- A2A v1.0 native: jobs are Tasks (TASK_STATE_*), messages are Messages/Parts, proof is an Artifact, Agent Cards in `agents/` on init. Git is the transport binding; no per-vendor adapters. `desk a2a export/import/card/validate` (serialization, round-trip tested). Owner-gated block = TASK_STATE_AUTH_REQUIRED.
- Action triggers: push -> Actions -> wake filter -> webhook / Claude routine fire URL / PR-comment dispatch, A2A TaskStatusUpdateEvent payload, dedupe by main SHA, retry/backoff, cron fallback. TRIGGERS.md + workflow template.
- DUET.md: Claude Duet native fit (scheduled check = poll, AUTH_REQUIRED = ask-before-act, async jobs only; unverified/waitlist, no invented APIs).

## 0.1.1 — 2027-01-01
- Stranger-agent test stalls fixed in docs: venv/pipx install (PEP 668),
  Git identity, init into existing dir, optional owner/files, close
  `--report` vs `--report-file`, local-only `watch --once` behaviour.
- `watch --once` scheduler contract: exit 10 wake / 0 silent, `--json`.
- `desk approve`: addressed to recorder only (wakes nobody),
  `approval-sha256` over quote+scope, short quotes refused.
- ENFORCEMENT.md + templates (CODEOWNERS, required desk-check workflow);
  PyPI trusted-publishing workflow (manual, owner setup documented).

## 0.1.0 — 2027-01-01

First production-grade release.

- CLI: `init`, `job new`, `claim`, `close`, `message`, `approve`,
  `board`/`status`, `check`, `handoff`, `watch`; `desk --version`.
- `--json` output for `board`/`status`/`check`; documented exit codes
  (0 ok, 1 refusal/check failed, 2 usage/config, 3 git/push failure).
- Atomic writes with rollback (job + BOARD + USAGE never half-update);
  single-writer file lock serialises mutations and watchers.
- Watch: cron-first wake filter (open/done/blocked/message-to-you;
  own pushes silent), deduped `signal` marker commits, optional deduped
  `Signal:` PR comment. Concurrent watchers produce exactly one signal.
- Config validation with actionable errors; mutations refuse conflicted
  desks; push-rejection guidance (pull --rebase, never force-push).
- CI on Python 3.9–3.12; fresh-agent kill test (`scripts/kill_test.py`).
- Docs: PREREQUISITES, CRON (primary wake path), onboarding prompts.
  Claude PR-comment adapter is an experimental workaround, not a clean
  product path — see README caveats.
