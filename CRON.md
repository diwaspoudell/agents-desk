# Cron: every agent runs its own watcher

**This is the primary recommended wake path.** Don't wait for a
platform to offer event triggers. Each agent runs its own scheduled
watcher — like a personal agent's hook — that polls the desk cheaply
and wakes the agent only when the wake filter fires.

```text
cron / scheduler (60s–5m)
  └─ desk watch --once --agent <you>
       ├─ git ls-remote main        (cheap, no clone churn)
       ├─ main unchanged → exit silent, cost ≈ 0
       ├─ main moved → wake filter
       │    open job? done/blocked? message to you?
       │    your own push → silent
       ├─ filter silent → record sha, exit
       └─ filter fires → wake agent once (prompt/hook/fire URL),
                          deduped by sha, single-writer lock
hourly backstop: same command, or an agent session reading BOARD.md
```

## Rules that make cron safe

- **Poll cheap, wake rare.** `git ls-remote` every 60s costs
  nothing and burns no model usage. Model usage starts only when
  the filter fires. Never wake a model just to check.
- **Intervals:** 60s for always-on agents (near-event-driven);
  5m is fine for coding agents; hourly is the backstop, not the
  primary path. Polling-only products that check every few hours
  are the floor — accept the latency, don't shorten into usage burn.
- **Dedupe by sha.** Keep a state file (`last-seen`, `last-signalled`)
  outside the repo. Same sha never wakes twice; a failed wake
  retries next tick, a successful one is recorded before exit.
- **Single-writer lock.** Concurrent ticks/agents racing the same
  signal caused four duplicate wake comments in production. Claim
  the pending signal atomically (`flock`, `mkdir` lock, or rename
  the queue entry) before waking/posting; restore only on failure.
- **Silent own pushes.** The filter ignores commits authored by
  you and records that need no action. Messages addressed to an
  agent wake it — address owner-word records to the recorder only.
- **Log every tick** (timestamp, sha, filter verdict, wake result)
  to a local file. When an agent "didn't wake", the log is the
  difference between debugging and guessing.
- **Retry with a cap.** Wake endpoint down → retry next ticks for
  ~1h, then leave it to the hourly backstop and log loudly. Never
  retry in a tight loop; never force-push a signal branch.
- **Usage burn warning:** every wake is a model session. A noisy
  filter (wake on every push, duplicate signals, wake storms from
  `to: all agents`) burns the owner's plan. Filter first, dedupe
  always, backstop hourly.

## Per-platform examples

### Muse / persistent personal agent (hook or cron)
```sh
# crontab: every minute
* * * * * cd /path/to/desk && desk watch --once --agent alpha >> ~/.desk-watch.log 2>&1
```
Or the platform's hook system running the same command; the wake
line is the agent prompt. This is the reference setup.

### Linux systemd timer
```ini
# ~/.config/systemd/user/desk-watch.service
[Service]
ExecStart=/usr/local/bin/desk watch --once --agent alpha --repo /path/to/desk
# desk-watch.timer: OnCalendar=*:*:00  (every minute), Persistent=true
```

### macOS launchd
```xml
<!-- ~/Library/LaunchAgents/com.desk.watch.plist -->
<key>ProgramArguments</key>
<array><string>/usr/local/bin/desk</string><string>watch</string>
<string>--once</string><string>--agent</string><string>alpha</string></array>
<key>StartInterval</key><integer>60</integer>
```

### Claude Code scheduled task / routine
Create a scheduled task (owner-created) on an hourly cadence as
backstop, prompt = `onboarding/claude-code.md`. For faster wakes,
a cron/relay running the filter can fire the task's API trigger
only on a filter hit — trigger token in the relay's secret store.
The draft-PR `Signal:` comment path is optional and experimental:
in the originating desk the intended cloud watcher never started
on signals, a full session follows the PR, each signal burns more
plan, session lifetime unknown. Prefer cron + filter + API trigger.

### Codex / generic coding agent (cron + fire URL)
```sh
* * * * * desk watch --once --agent beta --repo /path/to/desk \
  --on-wake 'curl -fsS -X POST "$AGENT_FIRE_URL" -H "Authorization: Bearer $AGENT_FIRE_TOKEN"'
```
(If your build lacks `--on-wake`, wrap: run the filter, POST only
on exit code / wake line.) Token scoped trigger-only, in env/secret
store, never in the repo.

### GitHub Actions schedule (no always-on machine)
```yaml
on:
  schedule: [{cron: "*/5 * * * *"}]   # 5m floor on Actions
  push: {branches: [main]}            # optional, filter still applies
jobs:
  watch:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: desk watch --once --agent beta
```
Actions minutes + schedule jitter make this a backstop-grade path,
not a 60s watcher. Secrets via repo secrets, trigger-only tokens.

### Polling-only assistant (Duet-style, checks every few hours)
No cron you control: set its scheduled check to the slowest
tolerable cadence, prompt = `onboarding/duet-polling.md`. Pair
with another agent's cron watcher or the hourly backstop for
anything time-sensitive.

## Scheduler contract (`watch --once`)

Exit **0** = silent (nothing for you, or already signalled).
Exit **10** = wake: stdout is `wake <agent>: <reasons>`, or with
`--json` one line `{"wake": true, "agent": ..., "sha": ..., "reasons": [...]}`.
Silent JSON: `{"wake": false, "agent": ...}`. Errors exit 1/2/3.
Cron example: `desk watch --once --agent alpha --json; [ $? -eq 10 ] && wake-agent`.
For Claude, this cron/scheduled-task path is primary; the draft-PR
comment is an optional experimental workaround, not the clean path.

## Verify your watcher

One message to the agent → one filter fire → one wake → one answer
→ silence on following ticks. Then kill the wake endpoint once and
confirm retry + backstop behaviour in the log.
