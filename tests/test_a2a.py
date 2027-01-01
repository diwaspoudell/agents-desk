import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src"),
       "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
def desk(cwd, *a, inp=None):
    return subprocess.run([sys.executable, "-m", "desk", *a], cwd=cwd,
                          env=ENV, capture_output=True, text=True, input=inp)
class A2A(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        assert desk(self.d, "init", ".", "--agents", "alpha,beta").returncode == 0
        assert desk(self.d, "job", "new", "fix-login", "--title", "Login works",
                    "--files", "src/login.py", "--open").returncode == 0
    def test_cards_in_init(self):
        card = json.loads((Path(self.d) / "agents/alpha.agent-card.json").read_text())
        self.assertEqual(card["supportedInterfaces"][0]["protocolBinding"], "GIT")
        self.assertEqual(card["supportedInterfaces"][0]["protocolVersion"], "1.0")
        self.assertEqual(desk(self.d, "a2a", "validate", "agents/alpha.agent-card.json").stdout.strip(),
                         "valid A2A agent-card")
    def test_state_matrix_and_round_trip(self):
        for status, state in [("open", "TASK_STATE_SUBMITTED")]:
            task = json.loads(desk(self.d, "a2a", "export", "001").stdout)
            self.assertEqual(task["status"]["state"], state)
            self.assertEqual(task["metadata"]["desk"]["files"], ["src/login.py"])
        desk(self.d, "claim", "001", "--by", "alpha")
        task = json.loads(desk(self.d, "a2a", "export", "001").stdout)
        self.assertEqual(task["status"]["state"], "TASK_STATE_WORKING")
        desk(self.d, "close", "001", "--done", "--report", "## Checked, with proof\n- tests green")
        task = json.loads(desk(self.d, "a2a", "export", "001").stdout)
        self.assertEqual(task["status"]["state"], "TASK_STATE_COMPLETED")
        self.assertIn("tests green", task["artifacts"][0]["parts"][0]["text"])
        # import into a fresh desk: core fields survive
        d2 = tempfile.mkdtemp(); desk(d2, "init", ".", "--agents", "gamma")
        r = desk(d2, "a2a", "import", "-", inp=json.dumps(task))
        self.assertEqual(r.returncode, 0, r.stderr)
        back = json.loads(desk(d2, "a2a", "export", "001").stdout)
        self.assertEqual(back["status"]["state"], "TASK_STATE_COMPLETED")
        self.assertEqual(back["metadata"]["desk"]["title"], "Login works")
        self.assertEqual(back["metadata"]["desk"]["files"], ["src/login.py"])
    def test_blocked_owner_gate_is_auth_required(self):
        desk(self.d, "claim", "001", "--by", "alpha")
        desk(self.d, "close", "001", "--blocked",
             "--report", "## Checked, with proof\n- blocked: owner approval needed to publish")
        task = json.loads(desk(self.d, "a2a", "export", "001").stdout)
        self.assertEqual(task["status"]["state"], "TASK_STATE_AUTH_REQUIRED")
    def test_malformed_rejected(self):
        for bad in ['{"id":"x"}', '{"id":"x","status":{"state":"open"}}',
                    '{"messageId":"m","role":"ROLE_NOPE","parts":[{"text":"hi"}]}',
                    '{"name":"a"}']:
            # last is a Task missing status (no card fields) -> rejected
            r = desk(self.d, "a2a", "validate", "-", inp=bad)
            self.assertNotEqual(r.returncode, 0, bad)
    def test_message_import(self):
        msg = {"messageId": "m1", "role": "ROLE_AGENT",
               "parts": [{"text": "hello beta", "mediaType": "text/plain"}],
               "metadata": {"desk": {"to": "beta", "about": "hi", "from": "alpha"}}}
        r = desk(self.d, "a2a", "import", "-", inp=json.dumps(msg))
        self.assertEqual(r.returncode, 0, r.stderr)
if __name__ == "__main__":
    unittest.main()

class Triggers(unittest.TestCase):
    def test_payload_and_dedupe(self):
        sys.path.insert(0, str(ROOT / "src"))
        from desk.cli import trigger_payload, dispatch_trigger
        cfg = {"name": "my-desk"}
        p = trigger_payload("beta", "abc123", ["job 001 open"], cfg)
        self.assertEqual(p["taskId"], "001")
        self.assertEqual(p["metadata"]["desk"]["dedupeKey"], "abc123")
        self.assertIn("status", p)
        state = {"last_triggered": "abc123"}
        self.assertFalse(dispatch_trigger("webhook", cfg, "beta", "abc123", ["job 001 open"], state))
