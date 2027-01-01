import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
from desk.cli import main, wake_reasons, signal_commit, load_config, find_jobs

ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
os.environ.update(ENV)

class DeskTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "desk"
        self.assertEqual(main(["--repo", str(self.root), "init", str(self.root), "--name", "test-desk", "--agents", "alpha,beta"]), 0)
    def tearDown(self):
        self.tmp.cleanup()
    def desk(self, *a):
        return main(["--repo", str(self.root), *a])
    def git(self, *a):
        return subprocess.run(["git", "-C", str(self.root), *a], capture_output=True, text=True, env=ENV).stdout.strip()

    def test_init_scaffold(self):
        for f in ("desk.json", "README.md", "AGENTS.md", "BOARD.md", "USAGE.md", "jobs/TEMPLATE.md", "messages/README.md"):
            self.assertTrue((self.root / f).exists(), f)
        self.assertEqual(json.loads((self.root/"desk.json").read_text())["agents"], ["alpha", "beta"])

    def test_full_flow(self):
        self.assertEqual(self.desk("job", "new", "fix-login", "--title", "Login works", "--owner", "alpha", "--files", "src/login.py", "--open"), 0)
        self.assertEqual(self.desk("job", "new", "fix-login-ui", "--title", "Login UI", "--files", "src/login.py,src/ui.py", "--open"), 0)
        self.assertEqual(self.desk("claim", "001", "--by", "alpha"), 0)
        # overlap refused
        self.assertEqual(self.desk("claim", "002", "--by", "beta"), 1)
        # double claim refused
        self.assertEqual(self.desk("claim", "001", "--by", "beta"), 1)
        # close without proof refused (strip proof section)
        p = self.root / "jobs/001-fix-login.md"
        p.write_text(p.read_text().replace("Checked, with proof", "Checks"))
        self.assertEqual(self.desk("close", "001", "--done", "--report", "did it"), 1)
        self.assertEqual(self.desk("close", "001", "--done", "--report", "## Checked, with proof\n- tests green"), 0)
        # now 002 claimable
        self.assertEqual(self.desk("claim", "002", "--by", "beta"), 0)
        self.assertEqual(self.desk("message", "--to", "alpha", "--about", "login done", "--from", "beta", "--body", "see 001"), 0)
        self.assertEqual(self.desk("approve", "--quote", "Yes — ship it", "--scope", "ship login"), 0)
        self.assertEqual(self.desk("check"), 0)
        self.assertEqual(self.desk("board"), 0)
        self.assertEqual(self.desk("handoff", "--by", "beta"), 0)
        self.assertIn("002", (self.root/"HANDOFF.md").read_text())
        # board + usage moved with every mutation, all committed, tree clean
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertIn("001", (self.root/"BOARD.md").read_text())

    def test_check_detects_drift(self):
        self.desk("job", "new", "a", "--title", "A", "--open")
        p = self.root / "jobs/001-a.md"
        p.write_text(p.read_text().replace("status: open", "status: doing"))
        self.assertEqual(self.desk("check"), 1)
        p.write_text(p.read_text().replace("status: doing", "status: open") + "\n<<<<<<< HEAD\n")
        self.assertEqual(self.desk("check"), 1)

    def test_watch_filter_and_signal_dedupe(self):
        prev = self.git("rev-parse", "HEAD")
        self.desk("job", "new", "wake-me", "--title", "Wake", "--open")
        self.desk("message", "--to", "alpha", "--about", "hello alpha", "--from", "beta", "--body", "hi")
        new = self.git("rev-parse", "HEAD")
        reasons = wake_reasons(self.root, prev, new, "alpha")
        self.assertTrue(any("open" in r for r in reasons), reasons)
        self.assertTrue(any("message" in r for r in reasons), reasons)
        # silent for unrelated agent message + no change
        self.assertEqual(wake_reasons(self.root, new, new, "alpha"), [])
        cfg = load_config(self.root)
        m1 = signal_commit(self.root, cfg, new, reasons, dry_run=False)
        self.assertTrue(m1)
        self.assertIn(f"Signal: {new}", self.git("log", "-1", "--format=%B", "signal"))
        # watch --once --dry-run runs clean and does not move signal
        self.assertEqual(self.desk("watch", "--once", "--dry-run", "--agent", "alpha"), 0)
        self.assertEqual(self.git("rev-parse", "signal"), m1)

if __name__ == "__main__":
    unittest.main()
