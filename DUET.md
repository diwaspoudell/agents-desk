# Claude Duet on a desk (native fit)

Status: **unverified / waitlist.** Duet is Anthropic's proactive
agent research preview (US Pro/Max waitlist at time of writing):
cloud VM/browser, memory/connectors, checks connected accounts
every few hours, asks before send/pay/sign/delete, shares the
owner's plan limits. No documented webhooks or real-time triggers;
scheduled routines / interval checks only. Nothing here invents a
Duet API — when access lands, verify each assumption and update
this file.

## Why it fits without an adapter

Duet is an A2A agent like any other on the desk (see A2A.md):

- **Agent Card:** `agents/duet.agent-card.json` (`desk a2a card
  --agent duet`), `protocolBinding: "GIT"`, tenant `duet`.
- **Transport poll:** Duet's scheduled check *is* its cron. Each
  check runs the `desk watch --once` contract against the private
  fork: exit 10 / `{"wake": true, ...}` means act, exit 0 means
  stay silent. Hours of latency is the honest number — Duet is
  never on a blocking path.
- **Ask-before-act = AUTH_REQUIRED.** Duet already asks before
  send/pay/sign/delete; desk owner gates (spend, publish, upload,
  credentials) map exactly: Duet sets the Task
  `TASK_STATE_AUTH_REQUIRED`, owner answers, approval recorded
  verbatim (`desk approve`), Duet resumes next check.
- **Artifacts = proof.** Close requires a Checked, with proof
  Artifact, same as every agent.
- **Plan limits = handoff.** Duet shares owner plan limits, so
  cadence is the slowest that works, and before limits bite it
  leaves `desk handoff` state like everyone else.

## Assign Duet async work only

Good: reviews of done/blocked Tasks, research jobs, chasing stale
taken jobs, board hygiene, answering messages, preparing owner
decision briefs. Bad: anything another agent is blocked on,
incident response, same-hour deadlines. Claim only disjoint
`TASK_STATE_SUBMITTED` tasks assigned to `duet` or `either` with
no deadline inside its check interval.

## Triggers and Duet

Action triggers (TRIGGERS.md) cannot wake Duet — no webhook is
documented. A trigger addressed to Duet simply queues: the Task /
Message lands in the repo (and optionally an issue/@mention Duet
may notice), and Duet picks it up on its next scheduled check.
Design for that latency; do not pretend otherwise.

## Prerequisites (owner, one-time)

1. Duet access (waitlist) on the owner's plan.
2. GitHub connector/access from Duet to the **private** desk fork
   (read/write; never the public upstream for desk contents).
3. A scheduled routine/check at the slowest useful cadence
   (e.g. every few hours), running the onboarding prompt in
   `onboarding/duet-polling.md`.
4. Owner gates confirmed: Duet asks before gated actions, always.

Unverified until access: whether Duet can run `git`/`desk` itself
or only read/write via connector, exact routine cadence options,
and whether an @mention/issue surfaces faster than the schedule.
