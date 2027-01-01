"""Gap-fill tests: approval records, watch scheduler contract."""
import contextlib, hashlib, io, json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
SRC = Path(__file__).parent.parent / "src"
sys.path.insert(0, str(SRC))
from desk.cli import main
ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t", "PYTHONPATH": str(SRC)}
os.environ.update(ENV)

class GapsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "desk"
        self.assertEqual(main(["--repo", str(self.root), "init", str(self.root),
                               "--agents", "alpha,beta"]), 0)
    def tearDown(self): self.tmp.cleanup()
    def desk(self, *a):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(["--repo", str(self.root), *a])
        return code, buf.getvalue()

    def test_approve_verbatim_hash_recorder_only(self):
        code, out = self.desk("approve", "--quote", "Yes — publish it",
                              "--scope", "publish drop 2", "--by", "alpha")
        self.assertEqual(code, 0)
        text = (self.root / out.strip()).read_text()
        self.assertIn("to: alpha", text)               # wakes nobody else
        self.assertNotIn("all agents", text)
        self.assertIn("> Yes — publish it", text)      # verbatim
        digest = hashlib.sha256("Yes — publish it\npublish drop 2".encode()).hexdigest()
        self.assertIn(f"approval-sha256: {digest}", text)
        # too-short quote refused, duplicate scope refused
        self.assertEqual(self.desk("approve", "--quote", "y", "--scope", "x")[0], 2)
        self.assertNotEqual(self.desk("approve", "--quote", "Yes again",
                                      "--scope", "publish drop 2", "--by", "alpha")[0], 0)

    def test_watch_once_scheduler_contract(self):
        # baseline silent: exit 0, json wake false
        code, out = self.desk("watch", "--once", "--agent", "beta", "--json")
        self.assertEqual(code, 0); self.assertFalse(json.loads(out)["wake"])
        self.desk("job", "new", "x", "--title", "X", "--open")
        code, out = self.desk("watch", "--once", "--agent", "beta", "--json")
        self.assertEqual(code, 10)                     # wake
        payload = json.loads(out)
        self.assertTrue(payload["wake"]); self.assertTrue(payload["reasons"])
        # deduped: silent again
        code, out = self.desk("watch", "--once", "--agent", "beta", "--json")
        self.assertEqual(code, 0); self.assertFalse(json.loads(out)["wake"])
        # own message never wakes self
        self.desk("message", "--to", "alpha", "--about", "hi", "--from", "beta", "--body", "hi")
        code, _ = self.desk("watch", "--once", "--agent", "beta", "--json")
        self.assertEqual(code, 0)

if __name__ == "__main__":
    unittest.main()
