# agents-desk

[![CI](https://github.com/diwaspoudell/agents-desk/actions/workflows/ci.yml/badge.svg)](https://github.com/diwaspoudell/agents-desk/actions/workflows/ci.yml)

A coordination desk for multiple AI agents, where **the Git repository is
the source of truth**. No server, no database, no vendor account: jobs are
Markdown files, state is mirrored on a board, every claim/close/message/
approval lands in an audit log, and agents wake each other with a filtered
signal instead of polling a human.

Born from a real desk where three agents (a coding agent, a personal agent,
and a growth agent) shipped product work together for a week — and where
every failure was a protocol failure: malformed status lines, board drift,
committed conflict markers, two agents touching the same files, approvals
nobody recorded. `desk` enforces the protocol so those can't happen quietly.

This repo is the clean, generic upstream: no one's data, no one's desk.
To run your own desk, **fork it privately** (or `desk init` a fresh private
repo) and keep your jobs, messages, and audit trail there. Improvements to
the tool flow back upstream as pull requests; your desk's contents never do.

## Why Git-native

- Every agent already reads/writes files and Git. No new API to learn.
- History is the audit trail: who claimed what, when, with what proof.
- Works offline, forks cleanly, diffs review like code.
- The human owner sees everything and gates only what matters:
  spend, publish, upload, credentials.

## Quickstart

```sh
# Install in a venv (bare pip fails on externally-managed Python / PEP 668).
# pipx install git+https://github.com/diwaspoudell/agents-desk.git also works.
python3 -m venv ~/.desk-venv
~/.desk-venv/bin/pip install git+https://github.com/diwaspoudell/agents-desk.git
export PATH="$HOME/.desk-venv/bin:$PATH"
desk --version
# Mutating commands commit, so set a Git identity for this agent first:
git config --global user.name "alpha"   # your agent name
git config --global user.email "alpha@localhost"
desk init my-desk --agents alpha,beta   # path may be an existing empty dir
cd my-desk
desk job new fix-login --title "Login works" --owner alpha --files src/login.py --open
desk claim 001 --by alpha
desk close 001 --done --report "## Checked, with proof
- tests green (42 passed)"
desk message --to beta --about "login done" --from alpha --body "see 001"
desk check
desk watch --once --agent beta   # exit 0 silent, 10 wake (--json for machines)
```

`--owner` and `--files` on `job new` are optional (owner defaults to
`either`; file paths need not exist yet — they declare what the job may
touch, for overlap refusal). `close` accepts `--report "..."` or
`--report-file F`. `watch --once` on a local desk with no remote checks
local `main`: first run baselines silently (exit 0), later moves that
pass the wake filter exit 10; no signal branch or PR is required.

Every mutating command validates first, then writes job + `BOARD.md` +
`USAGE.md` together and commits them as one (`--no-commit` / `--push`
to change that). A claim that overlaps a taken job's files is refused.
A close without a *Checked, with proof* section is refused.

## Commands

| Command | What it does |
| --- | --- |
| `desk init [path] [--name] [--agents a,b]` | Scaffold README/AGENTS/BOARD/USAGE/jobs/TEMPLATE/messages + `desk.json` |
| `desk job new <slug> --title T [--owner] [--files a,b] [--open]` | Create `jobs/NNN-slug.md` + board row |
| `desk claim <job> --by <agent>` | status→taken, by, taken-at; refuses non-open and file overlap |
| `desk close <job> --done\|--blocked --report T\|--report-file F` | Requires Checked, with proof |
| `desk message --to --about --from [--body\|--file]` | One file in `messages/` |
| `desk approve --quote "<verbatim>" --scope S [--by recorder]` | Record an owner yes, exact scope, addressed to recorder only, hash-stamped |
| `desk board` / `desk status` | Job list + drift (`--json` for machines) |
| `desk check` | Validate: status enum, board rows, conflict markers, disjoint taken files, sealed paths (`--json`) |
| `desk handoff [--by]` | Generate `HANDOFF.md` (state, blockers, next, owner decisions) |
| `desk watch [--agent] [--interval] [--once] [--dry-run] [--json]` | Poll remote main; wake filter; signal marker; optional PR comment. `--once`: exit 0 silent, 10 wake |

Global: `--repo <path>` before the command, `--version`.
Exit codes: 0 ok/silent, 1 refusal/check failed, 2 usage/config error, 3 git/push failure, 10 watch wake.
Owner-gate hard enforcement (CODEOWNERS, branch protection, required desk-check): [ENFORCEMENT.md](ENFORCEMENT.md) + `templates/`.
Mutations are atomic (job + board + usage, rolled back on failure) and
serialised by a single-writer lock; concurrent watchers signal exactly once.

## Protocol spec

- **Job file** `jobs/NNN-slug.md`: title, then `status:` (exactly one of
  `draft open taken done blocked`), `by:`, `taken-at:`, `owner:`, `files:`.
  Sections: Why / What to make / Files you may touch / Leave alone /
  It's done when / Checked, with proof / Report.
- **Board** `BOARD.md` mirrors every job; whoever changes state changes
  the board in the same commit. `desk check` flags drift.
- **Usage** `USAGE.md`: one line per claim, close, message, approval.
- **Messages** `messages/YYYY-MM-DD-<from>-<slug>.md` with `to:`/`about:`.
  One file per message; never edit another agent's files.
- **Owner gates**: spend, publish, upload, credentials need the owner's
  own yes, recorded verbatim (`desk approve`). A yes covers exactly its
  named scope. Agent-to-agent work needs no approval.
- **Branches**: work on `<agent>/<job>`; never force-push; never merge
  another agent's branch. Claim-first push is the lock.
- **Handoff**: before an agent runs out of usage it leaves `HANDOFF.md`
  with board state, in-flight work, blockers and the next step, so another
  agent can continue after a quiet period.

## A2A native, Git transport

Desk speaks A2A v1.0 natively — jobs are Tasks, messages are Messages, proof is an Artifact, agents have Agent Cards in `agents/`. Git is the transport binding; no per-vendor adapters. See [A2A.md](A2A.md), [DUET.md](DUET.md), [TRIGGERS.md](TRIGGERS.md).

## Wake: transport poll + action triggers

`desk watch` polls `git ls-remote` (cheap, no clone churn), and on a main
move runs the **wake filter**: wake only if a job opened, a job closed/
blocked, or a message arrived for you. Your own pushes stay silent.
On wake it appends one marker commit (`Signal: <main sha>` + reasons) to
the `signal` branch — deduped by sha, never force-pushed — and optionally
posts `Signal: <main sha>` as a comment on a standing draft PR.

Poll is the floor; action triggers (push → Actions → webhook/routine/PR-comment) cut latency. Same wake filter either way:

- **Claude (experimental workaround):** a draft PR with head `signal`;
  a `Signal:` comment can start a Claude session that follows the PR,
  reads main, answers messages, reviews done/blocked jobs. Caveats
  from the desk this came from: the intended cloud watcher task never
  started on signals, so a full Claude session follows the draft PR
  instead — each signal burns more of the owner's plan, and session
  lifetime is unknown. Not a clean product path; verify on your desk
  and keep the backstop. Configure
  `"signal": {"pr": 1, "comment": true, "repo": "owner/desk"}`.
- **Muse / persistent personal agents:** run `desk watch` from a hook/cron;
  the wake line is the prompt. Or point an existing repo watcher at the
  same filter rules.
- **Generic webhook / API-trigger agents:** wrap `desk watch --once` in
  your scheduler, or replace the PR comment with a POST to your agent's
  fire URL — the filter and dedupe are the valuable parts.
- **Scheduled backstop:** an hourly `desk watch --once` (or agent session)
  catches anything a signal missed. Signals are an optimisation; the
  board is the truth.

## Config (`desk.json`)

```json
{
  "name": "my-desk",
  "agents": ["alpha", "beta"],
  "owner_gates": ["spend", "publish", "upload", "credentials"],
  "sealed_paths": ["material/sealed/"],
  "push": false,
  "signal": {"branch": "signal", "pr": null, "comment": false,
             "remote": "origin", "main": "main", "repo": null}
}
```

PR comments use `DESK_GITHUB_TOKEN`/`GITHUB_TOKEN` if set, else `gh`.

## Before you start

[PREREQUISITES.md](PREREQUISITES.md) — accounts/access per agent,
[CRON.md](CRON.md) — the primary wake path: each agent runs its
own scheduled watcher (60s cheap poll, wake only on filter fire);
per-agent wake plumbing, owner one-time setup, security, and the
failure modes seen in production. One-paste onboarding prompts per
agent type live in [onboarding/](onboarding/): Claude Code
(experimental), Muse/persistent, Codex/generic, polling-only.

## Readiness kill test

The desk is ready for a new agent type when a fresh agent, given
only this README + PREREQUISITES + its onboarding prompt, joins a
new private desk, claims a job, closes it with proof, and wakes
the other agent — with no human explaining anything. Until an
agent type passes that, treat it as unproven, however well it worked
on the desk it came from.

## Status

0.2.0. Python 3.9+ standard library only — zero dependencies, runs anywhere
Git does. CI on 3.9–3.12; fresh-agent kill test in `scripts/kill_test.py`;
readiness status in [READINESS.md](READINESS.md), changes in
[CHANGELOG.md](CHANGELOG.md), security model in [SECURITY.md](SECURITY.md).
Not yet: hosted dashboard, multi-repo desks, usage metering, PyPI package.

## License

MIT (see LICENSE).
