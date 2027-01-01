# Readiness checklist

Ready for a new agent type when it passes the kill test with only
README + PREREQUISITES + CRON + its onboarding prompt. Status at 0.2.0:

- [x] Install from Git in a clean venv; `desk --version` works
- [x] CI green on Python 3.9–3.12 (tests + kill test)
- [x] Fresh-agent kill test scripted and passing (`scripts/kill_test.py`):
      alpha opens + messages, beta cron-wakes once (1 signal, deduped),
      claims, closes with proof, alpha wakes on done, `check --json` OK
- [x] Concurrent watchers/claims: exactly one signal / one claim winner
- [x] Malformed input, bad config, conflict markers, legacy-desk drift
      all refused/reported with actionable errors and documented exit codes
- [x] Cron-first wake guide per platform; PR-comment signal optional
- [ ] Claude PR-comment trigger: experimental workaround only (intended cloud
      watcher never started on signals in the origin desk; a full session
      follows the draft PR and burns plan; lifetime unknown) — not proven
      as a clean product path
- [ ] Hosted dashboard / multi-repo desks / usage metering: not built
- [ ] PyPI package: not published; install from Git

## 0.1.1 gap-fill
- [x] Stranger-agent test attempted (fresh agent, README URL only):
      read docs, installed 0.1.0 in venv after PEP 668 stall, then a
      platform security notice blocked executing installed code without
      owner approval — init/claim/close not completed by the stranger.
      Stalls found and fixed in docs: venv/pipx install, Git identity,
      init into existing empty dir, optional owner/files, close
      --report vs --report-file, local watch behaviour. Stall points
      retested scripted: init→open→claim→close→message→watch→check OK.
      Full unaided stranger run remains unverified pending owner approval.
- [x] Owner-gate enforcement templates: ENFORCEMENT.md, CODEOWNERS,
      required desk-check workflow; approve records recorder-only + hash
- [x] PyPI-ready: sdist+wheel build, twine check PASSED, trusted-
      publishing workflow (manual). Not published — owner PyPI account
      + publisher setup required (3 steps in publish.yml header)
- [x] Claude clean path = cron/scheduled task primary (CRON.md
      scheduler contract: watch --once exit 10 wake / 0 silent, --json,
      tested); PR-comment optional experimental workaround

## 0.2.0 A2A-native
- [x] A2A v1.0 native over git transport: Tasks/Messages/Artifacts/Agent
      Cards, export/import/validate round-trip tested, no adapters
- [x] Action triggers (push -> wake filter -> webhook/routine/PR
      signal) with cron poll fallback; Duet fit documented honestly
- [x] Kill test updated to scheduler contract (watch exit 10 = wake)
