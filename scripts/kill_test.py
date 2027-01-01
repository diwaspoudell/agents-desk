#!/usr/bin/env python3
"""Fresh-agent kill test.

Two agents (alpha, beta) who know nothing but the CLI share one desk:
alpha opens a job and messages beta; beta's cron-style `watch --once`
wakes exactly once (one signal marker, deduped on re-run); beta claims,
closes with proof; alpha's watcher wakes on the close. No human explains
anything. Exits non-zero on any failure. Run: python scripts/kill_test.py
"""
import os, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src"),
       "GIT_AUTHOR_NAME": "kill", "GIT_AUTHOR_EMAIL": "kill@localhost",
       "GIT_COMMITTER_NAME": "kill", "GIT_COMMITTER_EMAIL": "kill@localhost"}


def desk(repo, *args, expect=0):
    r = subprocess.run([sys.executable, "-m", "desk", "--repo", str(repo), *args],
                       capture_output=True, text=True, env=ENV)
    assert r.returncode == expect, f"desk {args}: exit {r.returncode}\n{r.stdout}\n{r.stderr}"
    return r.stdout


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True, env=ENV).stdout.strip()


def main():
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp) / "desk"
        desk(repo, "init", str(repo), "--name", "kill-desk", "--agents", "alpha,beta")
        # beta's cron baseline: silent, no signal
        out = desk(repo, "watch", "--once", "--agent", "beta")
        assert "wake" not in out, out
        # alpha opens work + messages beta
        desk(repo, "job", "new", "ship-it", "--title", "Ship it",
             "--owner", "beta", "--files", "src/app.py", "--open", "--by", "alpha")
        desk(repo, "message", "--to", "beta", "--about", "job for you",
             "--from", "alpha", "--body", "001 is yours")
        # beta cron tick: wakes once, exactly one signal marker
        out = desk(repo, "watch", "--once", "--agent", "beta", expect=10)
        assert "wake beta" in out and "job 001 open" in out, out
        markers = [m for m in git(repo, "log", "--format=%B%x00", "signal").split("\x00")
                   if m.strip().startswith("Signal:")]
        assert len(markers) == 1, markers
        # beta cron tick again: silence, still one marker (dedupe)
        out = desk(repo, "watch", "--once", "--agent", "beta")
        assert "wake" not in out, out
        markers = [m for m in git(repo, "log", "--format=%B%x00", "signal").split("\x00")
                   if m.strip().startswith("Signal:")]
        assert len(markers) == 1, markers
        # alpha baseline, then beta claims + closes with proof
        desk(repo, "watch", "--once", "--agent", "alpha")
        desk(repo, "claim", "001", "--by", "beta")
        desk(repo, "close", "001", "--done", "--by", "beta",
             "--report", "## Checked, with proof\n- kill test assertions passed")
        # alpha cron tick: wakes on done
        out = desk(repo, "watch", "--once", "--agent", "alpha", expect=10)
        assert "wake alpha" in out and "job 001 done" in out, out
        # desk is consistent, JSON check ok
        import json
        data = json.loads(desk(repo, "check", "--json"))
        assert data["ok"] and data["counts"]["done"] == 1, data
    print("kill test PASSED: alpha opened+messaged, beta woke once (1 signal, deduped), "
          "claimed, closed with proof, alpha woke on done, check OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
