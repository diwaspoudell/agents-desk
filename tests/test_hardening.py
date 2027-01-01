"""Production-hardening tests: concurrency, malformed input, legacy desks,
watch-filter matrix, JSON output, config validation, conflict refusal."""
import contextlib, io, json, os, subprocess, sys, tempfile, unittest
from pathlib import Path

SRC = Path(__file__).parent.parent / "src"
sys.path.insert(0, str(SRC))
from desk.cli import main, wake_reasons, load_config, DeskError

ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
       "PYTHONPATH": str(SRC)}
os.environ.update(ENV)


class HardeningTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "desk"
        self.assertEqual(main(["--repo", str(self.root), "init", str(self.root),
                               "--name", "test-desk", "--agents", "alpha,beta"]), 0)

    def tearDown(self):
        self.tmp.cleanup()

    def desk(self, *a):
        return main(["--repo", str(self.root), *a])

    def git(self, *a):
        return subprocess.run(["git", "-C", str(self.root), *a],
                              capture_output=True, text=True, env=ENV).stdout.strip()

    def capture(self, *a):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = self.desk(*a)
        return code, buf.getvalue()

    # -- concurrency: N watchers, exactly one signal marker ----------------
    def test_concurrent_watchers_one_signal(self):
        # baseline: beta watches once (state = current main, silent)
        self.assertEqual(self.desk("watch", "--once", "--agent", "beta"), 0)
        self.assertEqual(self.desk("job", "new", "race", "--title", "Race", "--open"), 0)
        sha = self.git("rev-parse", "HEAD")
        procs = [subprocess.Popen(
            [sys.executable, "-m", "desk", "--repo", str(self.root),
             "watch", "--once", "--agent", "beta"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=ENV)
            for _ in range(8)]
        outs = [p.communicate(timeout=60) for p in procs]
        self.assertTrue(all(p.returncode in (0, 10) for p in procs), outs)
        self.assertEqual(sum(p.returncode == 10 for p in procs), 1, outs)  # exactly one wakes
        log = self.git("log", "--format=%B%x00", "signal")
        markers = [m for m in log.split("\x00") if m.strip().startswith(f"Signal: {sha}")]
        self.assertEqual(len(markers), 1, f"expected 1 signal marker, got {len(markers)}")
        state = json.loads((self.root / ".desk-watch-state.json").read_text())
        self.assertEqual(state["last_signalled"], sha)
        # a later watcher stays silent, no second marker
        self.assertEqual(self.desk("watch", "--once", "--agent", "beta"), 0)
        log2 = self.git("log", "--format=%B%x00", "signal")
        self.assertEqual(len([m for m in log2.split("\x00") if m.strip().startswith("Signal:")]), 1)

    def test_concurrent_claims_one_winner(self):
        self.desk("job", "new", "only-one", "--title", "One", "--open")
        procs = [subprocess.Popen(
            [sys.executable, "-m", "desk", "--repo", str(self.root),
             "claim", "001", "--by", agent],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=ENV)
            for agent in ("alpha", "beta", "alpha", "beta")]
        codes = [p.communicate(timeout=60) and p.returncode for p in procs]
        self.assertEqual(sorted(codes), [0, 1, 1, 1], codes)

    # -- malformed inputs ----------------------------------------------------
    def test_malformed_inputs(self):
        self.assertEqual(self.desk("job", "new", "!!!", "--title", "X"), 2)
        self.assertEqual(self.desk("job", "new", "ok", "--title", "  "), 2)
        self.assertEqual(self.desk("job", "new", "ok", "--title", "X", "--files", "../escape.py"), 2)
        self.assertEqual(self.desk("job", "new", "ok", "--title", "X", "--files", "/abs.py"), 2)
        self.assertEqual(self.desk("claim", "999", "--by", "alpha"), 1)
        self.desk("job", "new", "real", "--title", "Real", "--open")
        self.assertEqual(self.desk("claim", "001", "--by", "bad name!"), 2)
        self.assertEqual(self.desk("message", "--to", "", "--about", "x", "--from", "alpha"), 2)
        self.assertEqual(self.desk("approve", "--quote", "", "--scope", "x"), 2)
        self.assertEqual(self.desk("watch", "--once", "--interval", "0"), 2)
        self.assertEqual(self.desk("close", "001", "--done", "--report-file", "/nonexistent.md"), 2)

    def test_config_validation(self):
        cfg = self.root / "desk.json"
        good = cfg.read_text()
        for bad in ('{not json', '[]', '{"bogus": 1}', '{"agents": "alpha"}',
                    '{"agents": ["a", "a"]}', '{"signal": {"pr": "one"}}',
                    '{"signal": {"comment": true}}', '{"signal": {"repo": "noslash"}}',
                    '{"push": "yes"}'):
            cfg.write_text(bad)
            with self.assertRaises(DeskError, msg=bad):
                load_config(self.root)
            self.assertEqual(self.desk("check"), 2, bad)
        cfg.write_text(good)
        self.assertEqual(self.desk("check"), 0)

    def test_conflict_markers_refuse_mutations(self):
        self.desk("job", "new", "a", "--title", "A", "--open")
        board = self.root / "BOARD.md"
        board.write_text(board.read_text() + "\n<<<<<<< HEAD\nx\n=======\ny\n>>>>>>> other\n")
        self.assertEqual(self.desk("claim", "001", "--by", "alpha"), 1)
        self.assertEqual(self.desk("message", "--to", "beta", "--about", "hi", "--from", "alpha"), 1)
        self.assertEqual(self.desk("check"), 1)  # read-only still reports

    # -- JSON output -----------------------------------------------------------
    def test_json_output(self):
        self.desk("job", "new", "a", "--title", "A", "--open", "--files", "src/a.py")
        code, out = self.capture("check", "--json")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertTrue(data["ok"]); self.assertEqual(data["counts"]["open"], 1)
        self.assertEqual(data["jobs"][0]["files"], ["src/a.py"])
        code, out = self.capture("board", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["jobs"][0]["id"], "001")
        code, out = self.capture("status", "--json")
        self.assertEqual(code, 0); json.loads(out)

    # -- legacy desk fixture (pre-CLI desk, drift and all) ---------------------
    def test_legacy_desk_check(self):
        legacy = Path(self.tmp.name) / "legacy"
        (legacy / "jobs" / "proj").mkdir(parents=True)
        (legacy / "messages").mkdir()
        (legacy / "BOARD.md").write_text(
            "# Board\n\n| # | What | Owner | State |\n|---|---|---|---|\n"
            "| 001 | Old job | alpha | done |\n| 002 | Sentence status | beta | done |\n")
        (legacy / "USAGE.md").write_text("# Usage\n")
        (legacy / "jobs" / "proj" / "001-old.md").write_text(
            "# 001. Old job\n\nstatus: done\nby: alpha\n\n## Report\nshipped\n")
        (legacy / "jobs" / "proj" / "002-sentence.md").write_text(
            "# 002. Sentence status\n\nstatus: done by beta on Tuesday\n\n## Report\nshipped\n")
        (legacy / "jobs" / "proj" / "003-no-row.md").write_text(
            "# 003. No board row\n\nstatus: open\nowner: either\n")
        code, out = None, io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(["--repo", str(legacy), "check", "--json"])
        self.assertEqual(code, 1)
        data = json.loads(out.getvalue())
        self.assertEqual(data["total"], 3)
        self.assertTrue(any("malformed status" in e for e in data["errors"]), data)
        self.assertTrue(any("no BOARD.md row" in w for w in data["warnings"]), data)
        self.assertTrue(any("Checked, with proof" in w for w in data["warnings"]), data)

    # -- watch filter matrix ---------------------------------------------------
    def test_watch_filter_matrix(self):
        def reasons(prev, agent="beta"):
            return wake_reasons(self.root, prev, self.git("rev-parse", "HEAD"), agent)

        # draft job: silent
        prev = self.git("rev-parse", "HEAD")
        self.desk("job", "new", "drafty", "--title", "Draft")
        self.assertEqual(reasons(prev), [])
        # message to other agent: silent; to me: wake; from me: silent
        prev = self.git("rev-parse", "HEAD")
        self.desk("message", "--to", "alpha", "--about", "for alpha", "--from", "beta", "--body", "x")
        self.assertEqual(reasons(prev), [])
        prev = self.git("rev-parse", "HEAD")
        self.desk("message", "--to", "beta", "--about", "for beta", "--from", "alpha", "--body", "x")
        self.assertTrue(any("message" in r for r in reasons(prev)))
        prev = self.git("rev-parse", "HEAD")
        self.desk("message", "--to", "all agents", "--about", "news", "--from", "alpha", "--body", "x")
        self.assertTrue(any("message" in r for r in reasons(prev)))
        # open job wakes; claim by other silent; done by other wakes; own done silent
        prev = self.git("rev-parse", "HEAD")
        self.desk("job", "new", "work", "--title", "Work", "--open")
        self.assertTrue(any("open" in r for r in reasons(prev)))
        prev = self.git("rev-parse", "HEAD")
        self.desk("claim", "002", "--by", "alpha")
        self.assertEqual(reasons(prev), [])
        prev = self.git("rev-parse", "HEAD")
        self.desk("close", "002", "--done", "--by", "alpha",
                  "--report", "## Checked, with proof\n- ok")
        self.assertTrue(any("done" in r for r in reasons(prev)))
        self.assertEqual(reasons(prev, agent="alpha"), [])  # own close silent
        # blocked wakes
        self.desk("job", "new", "stuck", "--title", "Stuck", "--open")
        self.desk("claim", "003", "--by", "alpha")
        prev = self.git("rev-parse", "HEAD")
        self.desk("close", "003", "--blocked", "--by", "alpha",
                  "--report", "## Checked, with proof\n- tried")
        self.assertTrue(any("blocked" in r for r in reasons(prev)))
        # no move: silent
        head = self.git("rev-parse", "HEAD")
        self.assertEqual(wake_reasons(self.root, head, head, "beta"), [])


if __name__ == "__main__":
    unittest.main()
