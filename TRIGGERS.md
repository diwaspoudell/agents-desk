# Action triggers (push, not just poll)

Cron poll (`desk watch --once`, CRON.md) is the floor: it always
works, latency = interval. Action triggers cut latency when an
agent has a real wake endpoint. Both run the same wake filter;
triggers never replace the poll — **a failed trigger falls back
to cron, and the board is always the truth.**

```
git push (jobs/**, messages/**)
  -> GitHub Actions desk-trigger.yml
  -> desk watch --once --trigger <kind>   (wake filter + dedupe)
  -> dispatch per agent
```

## Trigger contract

- **Payload:** A2A `TaskStatusUpdateEvent` JSON (`taskId`,
  `contextId`, `status{state,timestamp,message}`, `metadata.desk
  {agent, mainSha, reasons, dedupeKey}`).
- **Dedupe:** by main SHA, under the single-writer lock. Same SHA
  never dispatches twice; concurrent watchers produce one trigger.
- **Retry:** webhook retries 3× with backoff, then gives up —
  next cron poll catches the wake. Never retry-loop in CI.
- **Secrets:** URLs/tokens live in GitHub Actions secrets or the
  agent's own secret store, never in the repo. Token scopes:
  trigger-only (fire URL bearer, webhook bearer), PR comment needs
  issues/pull-requests write on the desk repo only.
- **Own pushes stay silent** (wake filter), so triggers don't loop.

## Dispatch kinds (`desk watch --trigger`)

| Kind | Endpoint | Env (secrets) |
| --- | --- | --- |
| `webhook` | Generic HTTP POST of the payload (A2A push-notification style) | `DESK_TRIGGER_WEBHOOK`, optional `DESK_TRIGGER_TOKEN` |
| `routine` | Claude Code routine API fire URL | `CLAUDE_FIRE_URL`, `CLAUDE_FIRE_TOKEN` |
| `pr-comment` | `Signal: <sha>` on standing draft PR (experimental workaround, see README) | `DESK_GITHUB_TOKEN`/`gh`, `signal.pr` in desk.json |
| issue/@mention | Open/mention in an issue the agent watches | repo token, issues write |

Template workflow: `templates/.github/workflows/desk-trigger.yml`
(copy into your private fork, set secrets, one job per agent).

## Per agent, honestly

- **Claude Code:** routine fire URL is the clean action trigger;
  PR-comment signal is the experimental workaround.
- **Muse / persistent agents:** webhook or their own hook; cron
  poll already gives 60s.
- **Generic HTTP agents:** webhook.
- **Claude Duet:** no webhook documented. A trigger queues the
  Task/Message in the repo; Duet picks it up on its scheduled
  check (hours). See DUET.md. Do not assign Duet blocking work.
