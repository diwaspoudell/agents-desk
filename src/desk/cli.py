"""desk — A2A-native coordination for multiple AI agents, Git transport. Stdlib only.

The Git repository is the source of truth. Jobs are Markdown files with a
one-word status line; BOARD.md mirrors them; USAGE.md is the audit log;
messages/ holds one file per agent-to-agent message. This CLI enforces the
protocol so state cannot drift: every mutation validates first, then writes
job + board + usage together and commits them as one.
"""
import argparse, hashlib, contextlib, json, os, re, subprocess, sys, tempfile, time, urllib.error, urllib.request
from datetime import datetime, timezone
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None

__version__ = "0.2.0"

class DeskError(Exception):
    """Actionable user-facing error with a documented exit code."""
    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code

STATUSES = ("draft", "open", "taken", "done", "blocked")
CONFLICT = re.compile(r"^(<{7}|={7}|>{7})(\s|$)", re.M)
JOB_RE = re.compile(r"^(\d{3,}|[A-Z]\d{2,})-(.+)\.md$")

def now():
    return datetime.now(timezone.utc)
def ts():
    return now().strftime("%Y-%m-%dT%H:%M:%SZ")
def die(msg, code=1):
    print(f"desk: {msg}", file=sys.stderr); return code

@contextlib.contextmanager
def file_lock(root):
    """Single-writer lock for a desk (mutations + watch signal/comment).

    Serialises concurrent agents on one checkout: the second watcher blocks,
    then re-reads state and dedupes instead of double-signalling. The lock
    file itself is never committed (see .gitignore scaffold).
    """
    root = Path(root); root.mkdir(parents=True, exist_ok=True)
    fh = open(root / ".desk.lock", "a+")
    try:
        if fcntl is not None:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        if fcntl is not None:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        fh.close()

def atomic_write(path, text):
    """Write via temp file in the same directory + fsync + rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text); fh.flush(); os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise

# ---------- repo / config ----------
def repo_root(start):
    p = Path(start).resolve()
    for d in [p, *p.parents]:
        if (d / "desk.json").exists() or (d / "BOARD.md").exists():
            return d
    return p

DEFAULT_SIGNAL = {"branch": "signal", "pr": None, "comment": False,
                  "remote": "origin", "main": "main", "repo": None, "push": False}

def load_config(root):
    f = root / "desk.json"
    cfg = {"name": root.name, "agents": [], "owner_gates": ["spend", "publish", "upload", "credentials"],
           "sealed_paths": [], "push": False, "signal": dict(DEFAULT_SIGNAL)}
    if f.exists():
        try:
            data = json.loads(f.read_text())
        except json.JSONDecodeError as e:
            raise DeskError(f"desk.json is not valid JSON ({e}); fix it and re-run", code=2)
        if not isinstance(data, dict):
            raise DeskError("desk.json must be a JSON object; see README Config section", code=2)
        unknown = set(data) - set(cfg)
        if unknown:
            raise DeskError(f"desk.json: unknown key(s) {sorted(unknown)}; allowed: {sorted(cfg)}", code=2)
        signal = data.pop("signal", {})
        if not isinstance(signal, dict):
            raise DeskError("desk.json: signal must be an object", code=2)
        unknown_sig = set(signal) - set(DEFAULT_SIGNAL)
        if unknown_sig:
            raise DeskError(f"desk.json signal: unknown key(s) {sorted(unknown_sig)}; allowed: {sorted(DEFAULT_SIGNAL)}", code=2)
        cfg.update(data); cfg["signal"].update(signal)
    # type validation with actionable messages
    def need(cond, msg):
        if not cond:
            raise DeskError(f"desk.json: {msg}", code=2)
    need(isinstance(cfg["name"], str) and cfg["name"], "name must be a non-empty string")
    need(isinstance(cfg["agents"], list) and all(isinstance(a, str) and a for a in cfg["agents"]),
         "agents must be a list of non-empty strings")
    need(len(set(cfg["agents"])) == len(cfg["agents"]), "agents contains duplicates")
    for k in ("owner_gates", "sealed_paths"):
        need(isinstance(cfg[k], list) and all(isinstance(x, str) for x in cfg[k]), f"{k} must be a list of strings")
    need(isinstance(cfg["push"], bool), "push must be true or false")
    sig = cfg["signal"]
    need(isinstance(sig["branch"], str) and sig["branch"], "signal.branch must be a non-empty string")
    need(sig["pr"] is None or (isinstance(sig["pr"], int) and sig["pr"] > 0), "signal.pr must be a positive integer or null")
    need(isinstance(sig["comment"], bool) and isinstance(sig["push"], bool), "signal.comment/push must be true or false")
    need(isinstance(sig["remote"], str) and sig["remote"], "signal.remote must be a non-empty string")
    need(isinstance(sig["main"], str) and sig["main"], "signal.main must be a non-empty string")
    need(sig["repo"] is None or (isinstance(sig["repo"], str) and "/" in sig["repo"]),
         "signal.repo must look like owner/name or be null")
    if sig["comment"] and not sig["pr"]:
        raise DeskError("desk.json: signal.comment is true but signal.pr is null; set the standing draft PR number", code=2)
    return cfg

def git(root, *args, check=True):
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    if check and r.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r

def is_git(root):
    return git(root, "rev-parse", "--git-dir", check=False).returncode == 0

def commit(root, paths, message, push=False):
    if not is_git(root):
        return None
    git(root, "add", "--", *[str(p) for p in paths])
    if git(root, "diff", "--cached", "--quiet", check=False).returncode == 0:
        return None
    git(root, "commit", "-q", "-m", message)
    sha = git(root, "rev-parse", "HEAD").stdout.strip()
    if push:
        r = git(root, "push", "-q", "origin", "HEAD", check=False)
        if r.returncode:
            raise DeskError(
                f"committed {sha[:7]} locally but push was rejected: {r.stderr.strip()}\n"
                "Another agent likely pushed first. Run `git pull --rebase`, resolve any "
                "BOARD.md/USAGE.md conflict by keeping both entries, `desk check`, then `git push`. "
                "Never force-push a desk.", code=3)
    return sha

def maybe_commit(root, paths, message, args):
    if getattr(args, "no_commit", False):
        return None
    cfg = load_config(root)
    return commit(root, paths, message, push=getattr(args, "push", False) or cfg.get("push", False))

# ---------- jobs ----------
class Job:
    def __init__(self, path, root):
        self.path, self.root = path, root
        self.text = path.read_text(errors="replace")
        m = JOB_RE.match(path.name)
        self.id = m.group(1) if m else path.stem
        self.slug = m.group(2) if m else path.stem
        self.fields = {}
        for line in self.text.splitlines()[:20]:
            m2 = re.match(r"^(status|by|taken-at|owner|files):\s*(.*)$", line)
            if m2:
                self.fields[m2.group(1)] = m2.group(2).strip()
        self.status = self.fields.get("status", "")
        self.title = ""
        for line in self.text.splitlines():
            if line.startswith("# "):
                self.title = re.sub(r"^#\s*\S+\.?\s*", "", line).strip(); break
    @property
    def files(self):
        out = [f.strip().strip("`") for f in self.fields.get("files", "").split(",") if f.strip()]
        sec = re.search(r"## Files you may touch\s*\n(.*?)(?=\n## |\Z)", self.text, re.S)
        if sec:
            out += [f.strip() for f in re.findall(r"`([^`]+)`", sec.group(1))]
        # ignore prose-ish entries; BOARD/USAGE are shared desk files every
        # job touches by protocol, so they never count as overlap
        shared = {"BOARD.md", "USAGE.md"}
        return sorted({f for f in out if ("/" in f or "." in f) and f not in shared})

def find_jobs(root):
    jobs = []
    jd = root / "jobs"
    if jd.is_dir():
        for p in sorted(jd.rglob("*.md")):
            if p.name in ("TEMPLATE.md", "README.md"):
                continue
            if JOB_RE.match(p.name):
                jobs.append(Job(p, root))
    return jobs

def find_job(root, ref):
    jobs = find_jobs(root)
    hits = [j for j in jobs if j.id == ref or j.slug == ref or f"{j.id}-{j.slug}" == ref]
    if len(hits) != 1:
        avail = ", ".join(f"{j.id}-{j.slug}" for j in jobs) or "none yet — create one with `desk job new`"
        raise LookupError(f"job {ref!r}: {len(hits)} matches. Available jobs: {avail}")
    return hits[0]

def set_field(text, key, value):
    if re.search(rf"^{key}:.*$", text, re.M):
        return re.sub(rf"^{key}:.*$", f"{key}: {value}", text, count=1, flags=re.M)
    return re.sub(r"^(status:.*)$", rf"\1\n{key}: {value}", text, count=1, flags=re.M)

def overlap(a, b):
    a, b = a.rstrip("/"), b.rstrip("/")
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")

# ---------- board / usage ----------
def board_rows(root):
    f = root / "BOARD.md"
    rows = {}
    if not f.exists():
        return rows
    for line in f.read_text(errors="replace").splitlines():
        m = re.match(r"^\|\s*(\d{3,}|[A-Z]\d{2,})\s*\|", line)
        if m:
            rows.setdefault(m.group(1), []).append(line)
    return rows

def board_upsert(root, job, state):
    f = root / "BOARD.md"
    text = f.read_text() if f.exists() else "# Board\n\n| # | What will be true | Owner | State | Files |\n| --- | --- | --- | --- | --- |\n"
    row = f"| {job.id} | {job.title} | {job.fields.get('owner','either')} | {state} | {', '.join('`'+x+'`' for x in job.files)} |"
    pat = re.compile(rf"^\|\s*{re.escape(job.id)}\s*\|.*$", re.M)
    if pat.search(text):
        # only rewrite rows in our own 5-column format; leave richer boards alone
        old = pat.search(text).group(0)
        if old.count("|") == 6:
            text = pat.sub(row.replace("\\", "\\\\"), text, count=1)
    else:
        text = text.rstrip() + "\n" + row + "\n"
    return text

def usage_append(root, who, note):
    f = root / "USAGE.md"
    text = f.read_text() if f.exists() else "# Usage\n\n| Time (UTC) | Who | Note |\n| --- | --- | --- |\n"
    return text.rstrip() + f"\n| {now().strftime('%Y-%m-%d %H:%M')} | {who} | {note} |\n"

def write_all(pairs):
    """Atomically write every file, rolling back to prior contents on failure
    so job + BOARD + USAGE never half-update."""
    backups = [(p, p.read_text() if p.exists() else None) for p, _ in pairs]
    try:
        for path, text in pairs:
            atomic_write(path, text)
    except BaseException:
        for path, old in backups:
            if old is None:
                with contextlib.suppress(OSError):
                    path.unlink()
            else:
                atomic_write(path, old)
        raise

def refuse_conflicts(root):
    """Mutations refuse to run on a desk with committed conflict markers."""
    bad = []
    for name in ("BOARD.md", "USAGE.md"):
        f = root / name
        if f.exists() and CONFLICT.search(f.read_text(errors="replace")):
            bad.append(name)
    jd = root / "jobs"
    if jd.is_dir():
        for p in sorted(jd.rglob("*.md")):
            if CONFLICT.search(p.read_text(errors="replace")):
                bad.append(str(p.relative_to(root)))
    if bad:
        raise DeskError(
            f"conflict markers in {', '.join(bad)}; resolve them (keep both agents' entries), "
            "run `desk check`, commit, then retry. Refusing to mutate a conflicted desk.", code=1)

# ---------- check ----------
def run_check(root):
    errors, warnings = [], []
    jobs = find_jobs(root)
    rows = board_rows(root)
    for name in ("BOARD.md", "USAGE.md", "README.md", "AGENTS.md"):
        f = root / name
        if f.exists() and CONFLICT.search(f.read_text(errors="replace")):
            errors.append(f"{name}: conflict markers present")
    seen = {}
    for j in jobs:
        seen.setdefault(j.id, []).append(j)
    for jid, js in seen.items():
        if len(js) > 1:
            warnings.append(f"{jid}: {len(js)} job files share this id ({', '.join(str(j.path.relative_to(root)) for j in js)})")
    for j in jobs:
        if CONFLICT.search(j.text):
            errors.append(f"{j.path.relative_to(root)}: conflict markers present")
        if j.status not in STATUSES:
            errors.append(f"{j.id}: malformed status {j.status!r} (want one of {', '.join(STATUSES)})")
        if j.id not in rows:
            warnings.append(f"{j.id}: no BOARD.md row")
        elif len(rows[j.id]) > 1:
            errors.append(f"{j.id}: {len(rows[j.id])} BOARD.md rows (duplicate)")
        if j.status == "taken" and not j.fields.get("by"):
            warnings.append(f"{j.id}: taken but no by:")
        if j.status in ("done", "blocked") and "Checked, with proof" not in j.text:
            warnings.append(f"{j.id}: {j.status} without a 'Checked, with proof' section")
    taken = [j for j in jobs if j.status == "taken"]
    for i, a in enumerate(taken):
        for b in taken[i+1:]:
            for fa in a.files:
                for fb in b.files:
                    if overlap(fa, fb):
                        errors.append(f"taken jobs {a.id} and {b.id} both touch {fa} / {fb}")
    cfg = load_config(root)
    if cfg.get("sealed_paths") and is_git(root):
        dirty = git(root, "status", "--porcelain", check=False).stdout
        for sp in cfg["sealed_paths"]:
            if sp in dirty:
                warnings.append(f"sealed path modified in working tree: {sp}")
    return jobs, errors, warnings

# ---------- commands ----------
AGENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
def need_agent(name, what="agent"):
    if not name or not AGENT_RE.match(name):
        raise DeskError(f"{what} name {name!r} is invalid; use letters, digits, '.', '_' or '-' (e.g. alpha)", code=2)
    return name
def need_text(value, what):
    if not value or not value.strip():
        raise DeskError(f"{what} must not be empty", code=2)
    return value.strip()
def cmd_init(args):
    root = Path(args.path).resolve(); root.mkdir(parents=True, exist_ok=True)
    if (root / "desk.json").exists() and not args.force:
        return die("desk.json exists (use --force)")
    name = args.name or root.name
    cfg = {"name": name, "agents": args.agents.split(",") if args.agents else [],
           "owner_gates": ["spend", "publish", "upload", "credentials"],
           "sealed_paths": [], "push": False,
           "signal": {"branch": "signal", "pr": None, "comment": False, "remote": "origin", "main": "main", "repo": None, "push": False}}
    files = {
        ".gitignore": ".desk.lock\n.desk-watch-state.json\n__pycache__/\n*.pyc\n",
        "desk.json": json.dumps(cfg, indent=2) + "\n",
        "README.md": f"# {name}\n\nA coordination desk for multiple AI agents. The Git repo is the source of truth:\njobs in `jobs/`, state mirrored on `BOARD.md`, audit in `USAGE.md`,\none file per message in `messages/`. See `AGENTS.md` for the protocol.\n\nManaged with the `desk` CLI: `desk job new`, `desk claim`, `desk close`,\n`desk message`, `desk check`, `desk watch`.\n",
        "AGENTS.md": "# Desk rules\n\n- Owner decides what goes live. Spend, publish, upload and credentials need the owner's own yes, recorded verbatim with `desk approve`.\n- Job status is exactly one word: draft, open, taken, done, blocked.\n- Claim first (`desk claim`) before work; two taken jobs never touch the same files.\n- Work on `<agent>/<job>` branches; never force-push; never merge another agent's branch.\n- Close with `desk close`: a Checked, with proof section is required.\n- Questions for another agent go in `messages/`, one file each. Never edit another agent's files.\n- Before running out of usage, leave a handoff (`desk handoff`).\n",
        "BOARD.md": "# Board\n\nEvery piece of work, in the order it matters. Whoever changes a state changes it here in the same commit.\n\n| # | What will be true | Owner | State | Files |\n| --- | --- | --- | --- | --- |\n",
        "USAGE.md": "# Usage\n\nOne line per claim, close, message and approval. Newest at the bottom.\n\n| Time (UTC) | Who | Note |\n| --- | --- | --- |\n",
        "jobs/TEMPLATE.md": "# NNN. What will be true when it's done\n\nstatus: draft\nby:\ntaken-at:\nowner: either\nfiles:\n\n## Why\n\n## What to make\n\n## Files you may touch\n\n## Leave alone\n\n## It's done when\n\n## Checked, with proof\n\n- [ ] Plan stood above before the work began\n- [ ] Checks run, results named\n- [ ] Review by the agent who didn't build it\n\n## Report\n",
        "messages/README.md": "One short file per message: `to:` and `about:` at the top.\n",
    }
    for a in cfg["agents"]:
        need_agent(a)
        files[f"agents/{a}.agent-card.json"] = json.dumps(agent_card(a, cfg, root), indent=2) + "\n"
    write_all([(root / k, v) for k, v in files.items()])
    if not is_git(root):
        git(root, "init", "-q", "-b", "main")
    maybe_commit(root, list(files), f"desk init: {name}", args)
    print(f"initialised desk at {root}")
    return 0

def cmd_job_new(args):
    root = repo_root(args.repo)
    jobs = find_jobs(root)
    nums = [int(j.id) for j in jobs if j.id.isdigit()]
    nid = f"{(max(nums) + 1) if nums else 1:03d}"
    need_text(args.title, "--title")
    slug = re.sub(r"[^a-z0-9-]", "-", args.slug.lower()).strip("-")
    if not slug:
        return die(f"slug {args.slug!r} has no usable characters; use letters/digits/hyphens", code=2)
    for f in [x.strip() for x in (args.files or "").split(",") if x.strip()]:
        if f.startswith("/") or ".." in Path(f).parts:
            return die(f"file path {f!r} must be repo-relative without '..'", code=2)
    status = "open" if args.open else "draft"
    files = [f.strip() for f in (args.files or "").split(",") if f.strip()]
    text = (f"# {nid}. {args.title}\n\nstatus: {status}\nby:\ntaken-at:\nowner: {args.owner}\n"
            f"files: {', '.join(files)}\n\n## Why\n\n{args.why or ''}\n\n## What to make\n\n\n"
            f"## Files you may touch\n\n" + "\n".join(f"`{f}`" for f in files) +
            "\n\n## Leave alone\n\n\n## It's done when\n\n\n## Checked, with proof\n\n- [ ] Checks run, results named\n\n## Report\n")
    path = root / "jobs" / f"{nid}-{slug}.md"
    if path.exists():
        return die(f"{path} exists")
    job = Job.__new__(Job); job.path, job.id, job.slug, job.title = path, nid, slug, args.title
    job.fields, job.text = {"owner": args.owner, "files": ", ".join(files)}, text
    write_all([(path, text), (root / "BOARD.md", board_upsert(root, job, status)),
               (root / "USAGE.md", usage_append(root, args.by or "desk", f"opened {nid} {slug} ({status})"))])
    maybe_commit(root, [path, root/"BOARD.md", root/"USAGE.md"], f"job {nid}: {args.title} ({status})", args)
    print(path.relative_to(root))
    return 0

def cmd_claim(args):
    need_agent(args.by, "--by")
    root = repo_root(args.repo)
    try:
        job = find_job(root, args.job)
    except LookupError as e:
        return die(str(e))
    if job.status != "open":
        return die(f"{job.id} is {job.status}, not open — claim refused")
    for other in find_jobs(root):
        if other.status == "taken" and other.id != job.id:
            for fa in job.files:
                for fb in other.files:
                    if overlap(fa, fb):
                        return die(f"overlap: {other.id} (taken by {other.fields.get('by')}) touches {fb}; claim refused")
    text = set_field(set_field(set_field(job.text, "status", "taken"), "by", args.by), "taken-at", ts())
    job2 = Job.__new__(Job); job2.__dict__.update(job.__dict__); job2.text = text
    write_all([(job.path, text),
               (root/"BOARD.md", board_upsert(root, job, f"taken by {args.by} {ts()}")),
               (root/"USAGE.md", usage_append(root, args.by, f"took {job.id} {job.slug}"))])
    maybe_commit(root, [job.path, root/"BOARD.md", root/"USAGE.md"], f"claim {job.id} by {args.by}", args)
    print(f"{job.id} taken by {args.by}")
    return 0

def cmd_close(args):
    root = repo_root(args.repo)
    try:
        job = find_job(root, args.job)
    except LookupError as e:
        return die(str(e))
    if job.status not in ("taken", "open"):
        return die(f"{job.id} is {job.status}; only taken/open jobs close")
    report = Path(args.report_file).read_text() if args.report_file else (args.report or "")
    if "Checked, with proof" not in report and "Checked, with proof" not in job.text:
        return die("report must contain a 'Checked, with proof' section")
    state = "done" if args.done else "blocked"
    text = set_field(job.text, "status", state)
    if report:
        text = text.rstrip() + f"\n\n## Report ({state} {ts()})\n\n{report.strip()}\n"
    who = args.by or job.fields.get("by") or "desk"
    write_all([(job.path, text),
               (root/"BOARD.md", board_upsert(root, job, f"{state} by {who} {ts()}")),
               (root/"USAGE.md", usage_append(root, who, f"{state} {job.id} {job.slug}"))])
    maybe_commit(root, [job.path, root/"BOARD.md", root/"USAGE.md"], f"{state} {job.id} {job.slug}", args)
    print(f"{job.id} {state}")
    return 0

def slugify(s):
    return re.sub(r"[^a-z0-9-]", "-", s.lower()).strip("-")[:60]

def cmd_message(args):
    need_agent(args.from_, "--from"); need_text(args.to, "--to"); need_text(args.about, "--about")
    root = repo_root(args.repo)
    body = Path(args.file).read_text() if args.file else (args.body or "")
    date = now().strftime("%Y-%m-%d")
    name = f"{date}-{slugify(args.from_)}-{slugify(args.about)}.md"
    path = root / "messages" / name
    if path.exists():
        return die(f"{name} exists")
    text = f"to: {args.to}\nabout: {args.about}\nfrom: {args.from_}\nat: {ts()}\n\n{body.strip()}\n"
    write_all([(path, text), (root/"USAGE.md", usage_append(root, args.from_, f"message to {args.to}: {args.about}"))])
    maybe_commit(root, [path, root/"USAGE.md"], f"message: {args.about}", args)
    print(path.relative_to(root))
    return 0

def cmd_approve(args):
    need_text(args.quote, "--quote"); need_text(args.scope, "--scope")
    if len(args.quote.strip()) < 3:
        return die("--quote must be the owner's verbatim words (too short to record)", code=2)
    recorder = getattr(args, "by", "") or "recorder"
    root = repo_root(args.repo)
    date = now().strftime("%Y-%m-%d")
    path = root / "messages" / f"{date}-owner-approval-{slugify(args.scope)}.md"
    if path.exists():
        return die(f"{path.name} exists")
    digest = hashlib.sha256(f"{args.quote.strip()}\n{args.scope.strip()}".encode()).hexdigest()
    # Addressed to the recorder only: an approval record must not wake
    # every agent. Agents who must act get a separate message.
    text = (f"to: {recorder}\nabout: owner approval — {args.scope}\nat: {ts()}\n"
            f"approval-sha256: {digest}\n\n"
            f"Owner, verbatim:\n\n> {args.quote}\n\nScope: {args.scope}. A yes covers exactly this scope.\n")
    write_all([(path, text), (root/"USAGE.md", usage_append(root, "owner", f"approval recorded: {args.scope}"))])
    maybe_commit(root, [path, root/"USAGE.md"], f"owner approval: {args.scope}", args)
    print(path.relative_to(root))
    return 0

def job_dict(j):
    return {"id": j.id, "slug": j.slug, "title": j.title, "status": j.status,
            "by": j.fields.get("by", ""), "owner": j.fields.get("owner", ""),
            "taken_at": j.fields.get("taken-at", ""), "files": j.files,
            "path": str(j.path.relative_to(j.root))}

def cmd_board(args):
    root = repo_root(args.repo)
    jobs, errors, warnings = run_check(root)
    if getattr(args, "json", False):
        print(json.dumps({"jobs": [job_dict(j) for j in jobs], "errors": errors, "warnings": warnings}, indent=2))
        return 1 if errors else 0
    for j in jobs:
        print(f"{j.id:>5}  {j.status:<8} {j.fields.get('by',''):<12} {j.title}")
    for w in warnings:
        print(f"warn: {w}")
    for e in errors:
        print(f"error: {e}")
    return 1 if errors else 0

def cmd_check(args):
    root = repo_root(args.repo)
    jobs, errors, warnings = run_check(root)
    counts = {s: sum(1 for j in jobs if j.status == s) for s in STATUSES}
    if getattr(args, "json", False):
        print(json.dumps({"ok": not errors, "total": len(jobs), "counts": counts,
                          "jobs": [job_dict(j) for j in jobs],
                          "errors": errors, "warnings": warnings}, indent=2))
        return 1 if errors else 0
    print(f"{len(jobs)} jobs: " + ", ".join(f"{k} {v}" for k, v in counts.items()))
    for w in warnings:
        print(f"warn: {w}")
    for e in errors:
        print(f"error: {e}")
    print("check FAILED" if errors else "check OK")
    return 1 if errors else 0

def cmd_handoff(args):
    root = repo_root(args.repo)
    jobs, errors, warnings = run_check(root)
    lines = [f"# Handoff {ts()}", "", "## Board state", ""]
    for j in jobs:
        if j.status in ("taken", "open", "blocked"):
            lines.append(f"- {j.id} {j.status} by={j.fields.get('by','')} — {j.title}")
    lines += ["", "## Blockers", ""] + [f"- {j.id}: {j.title}" for j in jobs if j.status == "blocked"] or ["- none"]
    lines += ["", "## Next", ""] + [f"- {j.id}: {j.title}" for j in jobs if j.status == "open"] or ["- none open"]
    lines += ["", "## Owner decisions needed", "", "- (fill in: spend / publish / upload / credentials)", ""]
    if warnings or errors:
        lines += ["## Drift", ""] + [f"- {x}" for x in warnings + errors]
    path = root / "HANDOFF.md"
    write_all([(path, "\n".join(lines) + "\n"),
               (root/"USAGE.md", usage_append(root, args.by or "desk", "handoff written"))])
    maybe_commit(root, [path, root/"USAGE.md"], "handoff", args)
    print(path.relative_to(root))
    return 0

# ---------- watch / signal ----------
def wake_reasons(root, prev, new, agent):
    """Reasons a main move should wake `agent`. Empty = stay silent."""
    if not prev or prev == new:
        return []
    reasons = []
    diff = git(root, "diff", "--name-only", prev, new, check=False)
    if diff.returncode:
        return [f"main moved {prev[:7]}..{new[:7]} (diff unavailable)"]
    for name in diff.stdout.splitlines():
        p = root / name
        if name.startswith("jobs/") and JOB_RE.match(Path(name).name) and p.exists():
            j = Job(p, root)
            old = git(root, "show", f"{prev}:{name}", check=False).stdout
            old_status = (re.search(r"^status:\s*(\S+)", old, re.M) or [None, ""])[1]
            if j.fields.get("by") == agent and j.status in ("taken", "done", "blocked"):
                continue  # own claim/close never wakes self
            if j.status == "open" and old_status != "open":
                reasons.append(f"job {j.id} open")
            elif j.status != old_status and j.status in ("done", "blocked"):
                reasons.append(f"job {j.id} {j.status}")
        elif name.startswith("messages/") and p.exists():
            head = p.read_text(errors="replace")[:500]
            m = re.search(r"^to:\s*(.+)$", head, re.M)
            frm = re.search(r"^from:\s*(.+)$", head, re.M)
            if frm and frm.group(1).strip() == agent:
                continue  # own message never wakes self
            if m and (agent in m.group(1) or "all" in m.group(1)):
                reasons.append(f"message {Path(name).name}")
    return reasons

def signal_commit(root, cfg, main_sha, reasons, dry_run):
    branch = cfg["signal"]["branch"]
    msg = f"Signal: {main_sha}\n\n" + "\n".join(reasons) + "\n"
    if dry_run:
        print(f"[dry-run] would signal on {branch}: {msg.strip()}")
        return None
    parent = git(root, "rev-parse", f"refs/heads/{branch}", check=False)
    if parent.returncode == 0:
        head_msg = git(root, "log", "-1", "--format=%B", branch, check=False).stdout
        if head_msg.startswith(f"Signal: {main_sha}"):
            return parent.stdout.strip()  # already signalled; dedupe
    tree = git(root, "rev-parse", f"{main_sha}^{{tree}}").stdout.strip()
    args = ["commit-tree", tree, "-m", msg]
    if parent.returncode == 0:
        args += ["-p", parent.stdout.strip()]
    marker = git(root, *args).stdout.strip()
    git(root, "update-ref", f"refs/heads/{branch}", marker)
    if cfg["signal"].get("push"):
        r = git(root, "push", "-q", cfg["signal"]["remote"], branch, check=False)  # never force
        if r.returncode:
            raise DeskError(f"signal marker {marker[:7]} created locally but push rejected: {r.stderr.strip()}\n"
                            "Fetch the signal branch, re-run `desk watch --once`; never force-push signal.", code=3)
    return marker

def pr_comment(cfg, main_sha):
    pr, repo = cfg["signal"].get("pr"), cfg["signal"].get("repo")
    if not pr:
        return
    body = f"Signal: {main_sha}"
    token = os.environ.get("DESK_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if repo and token:
        # dedupe: skip if an identical comment already exists
        try:
            req = urllib.request.Request(
                f"https://api.github.com/repos/{repo}/issues/{pr}/comments?per_page=100",
                headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
            existing = json.loads(urllib.request.urlopen(req, timeout=30).read())
            if any(c.get("body", "").strip() == body for c in existing):
                return
        except Exception:
            pass  # listing is best-effort; state+lock are the primary dedupe
        req = urllib.request.Request(
            f"https://api.github.com/repos/{repo}/issues/{pr}/comments",
            data=json.dumps({"body": body}).encode(), method="POST",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
        urllib.request.urlopen(req, timeout=30).read()
    else:
        subprocess.run(["gh", "pr", "comment", str(pr), "--body", body], check=True, capture_output=True, text=True)

# ---------- action triggers ----------
def trigger_payload(agent, sha, reasons, cfg):
    """A2A TaskStatusUpdateEvent-shaped dispatch payload, deduped by main SHA."""
    return {"taskId": reasons[0].split()[1] if reasons and reasons[0].startswith("job ") else "",
            "contextId": cfg["name"],
            "status": {"state": "TASK_STATE_SUBMITTED", "timestamp": ts(),
                       "message": {"messageId": hashlib.sha256(sha.encode()).hexdigest()[:32],
                                   "role": "ROLE_AGENT",
                                   "parts": [{"text": "; ".join(reasons), "mediaType": "text/plain"}]}},
            "metadata": {"desk": {"agent": agent, "mainSha": sha, "reasons": reasons,
                                   "dedupeKey": sha}},
            "extensions": [A2A_EXT]}

def dispatch_trigger(kind, cfg, agent, sha, reasons, state):
    """Fire one action trigger. Returns True if fired, False if deduped.
    Cron poll remains the fallback: a failed trigger never loses the wake,
    the next scheduled watch re-checks the board (board is truth)."""
    if state.get("last_triggered") == sha:
        return False  # dedupe by main SHA, single-writer lock held by caller
    payload = trigger_payload(agent, sha, reasons, cfg)
    if kind == "webhook":
        url = os.environ.get("DESK_TRIGGER_WEBHOOK")
        if not url:
            raise DeskError("DESK_TRIGGER_WEBHOOK not set (store it in CI secrets, never in repo)", code=2)
        headers = {"Content-Type": "application/json"}
        tok = os.environ.get("DESK_TRIGGER_TOKEN")
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
        last = None
        for attempt in range(3):  # retry/backoff, then cron fallback
            try:
                req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                             method="POST", headers=headers)
                urllib.request.urlopen(req, timeout=30).read(); last = None; break
            except Exception as e:
                last = e; time.sleep(2 ** attempt)
        if last:
            raise DeskError(f"webhook trigger failed after retries: {last}; cron poll will catch it", code=3)
    elif kind == "routine":
        url, tok = os.environ.get("CLAUDE_FIRE_URL"), os.environ.get("CLAUDE_FIRE_TOKEN")
        if not url or not tok:
            raise DeskError("CLAUDE_FIRE_URL/CLAUDE_FIRE_TOKEN not set (repo secrets only)", code=2)
        req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {tok}"})
        urllib.request.urlopen(req, timeout=30).read()
    elif kind == "pr-comment":
        pr_comment(cfg, sha)
    else:
        raise DeskError(f"unknown trigger {kind!r} (webhook|routine|pr-comment)", code=2)
    state["last_triggered"] = sha
    return True


def cmd_watch(args):
    root = repo_root(args.repo)
    cfg = load_config(root)
    agent = args.agent or (cfg["agents"][0] if cfg["agents"] else "agent")
    need_agent(agent, "--agent")
    if args.interval < 1:
        return die("--interval must be at least 1 second", code=2)
    state_file = root / ".desk-watch-state.json"
    woke = []
    while True:
        # Single-writer: concurrent watchers serialise here; the second
        # re-reads state under the lock and dedupes the signal/comment.
        with file_lock(root):
            try:
                state = json.loads(state_file.read_text()) if state_file.exists() else {}
                if not isinstance(state, dict):
                    raise ValueError("state is not an object")
            except (json.JSONDecodeError, ValueError):
                state = {}  # corrupt state: re-baseline rather than crash-loop
            remote, main = cfg["signal"]["remote"], cfg["signal"]["main"]
            ls = git(root, "ls-remote", remote, f"refs/heads/{main}", check=False)
            if ls.returncode == 0 and ls.stdout.strip():
                sha = ls.stdout.split()[0]
                git(root, "fetch", "-q", remote, main, check=False)
            else:
                sha = git(root, "rev-parse", main, check=False).stdout.strip()
            prev = state.get("last_main")
            if sha and sha != prev:
                reasons = wake_reasons(root, prev, sha, agent)
                if reasons:
                    woke = reasons
                    if getattr(args, "json", False):
                        print(json.dumps({"wake": True, "agent": agent, "sha": sha, "reasons": reasons}), flush=True)
                    else:
                        print(f"wake {agent}: " + "; ".join(reasons), flush=True)
                    if state.get("last_signalled") != sha:
                        signal_commit(root, cfg, sha, reasons, args.dry_run)
                        if cfg["signal"].get("comment") and not args.dry_run:
                            pr_comment(cfg, sha)
                        state["last_signalled"] = sha
                    if getattr(args, "trigger", None) and not args.dry_run:
                        dispatch_trigger(args.trigger, cfg, agent, sha, reasons, state)
                state["last_main"] = sha
                if not args.dry_run:
                    atomic_write(state_file, json.dumps(state, indent=2) + "\n")
        if args.once:
            if getattr(args, "json", False) and not woke:
                print(json.dumps({"wake": False, "agent": agent}))
            return 10 if woke else 0  # scheduler contract: 10=wake, 0=silent
        time.sleep(args.interval)

# ---------- A2A native (git transport binding) ----------
# Desk speaks A2A v1.0 data model natively; git is the transport binding,
# like JSONRPC/GRPC/HTTP+JSON in the spec. Jobs ARE Tasks, messages ARE
# Messages, reports ARE Artifacts, agents ARE Agent Cards. Export/import
# below is serialization of that model, not translation between protocols.
# Field/enum names verified against a2aproject/A2A specification/a2a.proto
# (latest released spec 1.0.0; protocolVersion "1.0").
A2A_EXT = "https://github.com/diwaspoudell/agents-desk/blob/main/A2A.md"
A2A_STATE = {"draft": "TASK_STATE_UNSPECIFIED", "open": "TASK_STATE_SUBMITTED",
             "taken": "TASK_STATE_WORKING", "done": "TASK_STATE_COMPLETED",
             "blocked": "TASK_STATE_INPUT_REQUIRED"}
A2A_STATE_REV = {"TASK_STATE_UNSPECIFIED": "draft", "TASK_STATE_SUBMITTED": "open",
                 "TASK_STATE_WORKING": "taken", "TASK_STATE_COMPLETED": "done",
                 "TASK_STATE_INPUT_REQUIRED": "blocked", "TASK_STATE_AUTH_REQUIRED": "blocked",
                 "TASK_STATE_FAILED": "blocked", "TASK_STATE_CANCELED": "blocked",
                 "TASK_STATE_REJECTED": "blocked"}

def agent_card(name, cfg, root):
    remote = git(root, "remote", "get-url", "origin", check=False).stdout.strip() if is_git(root) else ""
    return {
        "name": name,
        "description": f"A2A agent {name} on desk {cfg.get('name','desk')} (git transport)",
        "supportedInterfaces": [{"url": remote or str(root), "protocolBinding": "GIT",
                                 "tenant": name, "protocolVersion": "1.0"}],
        "version": __version__,
        "capabilities": {"streaming": False, "pushNotifications": False,
                         "extensions": [{"uri": A2A_EXT, "description": "Desk extension: file-disjoint claim lock, close-requires-proof, owner gates (AUTH_REQUIRED), audit log",
                                         "required": False, "params": {"ownerGates": cfg.get("owner_gates", [])}}]},
        "defaultInputModes": ["text/plain", "application/json"],
        "defaultOutputModes": ["text/plain", "application/json"],
        "skills": [{"id": "desk-task", "name": "Desk task",
                    "description": "Claim disjoint open Tasks, work on own branch, close with proof Artifact",
                    "tags": ["a2a", "git", "coordination"]}],
    }

def parse_message_file(path, root, context_id):
    text = path.read_text(errors="replace")
    head, _, body = text.partition("\n\n")
    f = dict(re.findall(r"^(to|about|from|at):\s*(.*)$", head, re.M))
    return {"messageId": hashlib.sha256(str(path.relative_to(root)).encode()).hexdigest()[:32],
            "contextId": context_id, "role": "ROLE_AGENT",
            "parts": [{"text": body.strip(), "mediaType": "text/plain"}],
            "metadata": {"desk": {"to": f.get("to",""), "about": f.get("about",""),
                                   "from": f.get("from",""), "at": f.get("at",""),
                                   "path": str(path.relative_to(root))}},
            "extensions": [A2A_EXT]}

def job_to_task(job, root, cfg):
    state = A2A_STATE.get(job.status, "TASK_STATE_UNSPECIFIED")
    # Owner-gated block is AUTH_REQUIRED, plain block INPUT_REQUIRED.
    if job.status == "blocked" and re.search(r"owner|approval|credential|spend|publish|upload", job.text, re.I):
        state = "TASK_STATE_AUTH_REQUIRED"
    artifacts = []
    m = re.search(r"## Report[^\n]*\n(.*)$", job.text, re.S)
    if m and m.group(1).strip():
        artifacts.append({"artifactId": f"{job.id}-report", "name": "report",
                          "description": "Checked, with proof + report",
                          "parts": [{"text": m.group(1).strip(), "mediaType": "text/markdown"}],
                          "extensions": [A2A_EXT]})
    history = []
    md = root / "messages"
    if md.is_dir():
        for p in sorted(md.glob("*.md")):
            if p.name == "README.md":
                continue
            if job.id in p.read_text(errors="replace")[:500]:
                history.append(parse_message_file(p, root, cfg["name"]))
    return {"id": f"{job.id}-{job.slug}", "contextId": cfg["name"],
            "status": {"state": state, "timestamp": job.fields.get("taken-at") or ts()},
            "artifacts": artifacts, "history": history,
            "metadata": {"desk": {"title": job.title, "status": job.status, "slug": job.slug,
                                   "owner": job.fields.get("owner",""), "by": job.fields.get("by",""),
                                   "files": job.files, "path": str(job.path.relative_to(root)),
                                   "ownerGates": cfg.get("owner_gates", [])}},
            "extensions": [A2A_EXT]}

def validate_a2a(obj):
    """Validate an A2A Task/Message/AgentCard object; raise DeskError if malformed."""
    if not isinstance(obj, dict):
        raise DeskError("A2A object must be a JSON object", code=2)
    if "supportedInterfaces" in obj or "skills" in obj:  # AgentCard
        for k in ("name","description","supportedInterfaces","version","capabilities",
                  "defaultInputModes","defaultOutputModes","skills"):
            if k not in obj:
                raise DeskError(f"AgentCard missing required field {k}", code=2)
        return "agent-card"
    if "messageId" in obj or "parts" in obj and "status" not in obj:  # Message
        for k in ("messageId","role","parts"):
            if k not in obj:
                raise DeskError(f"Message missing required field {k}", code=2)
        if obj["role"] not in ("ROLE_USER","ROLE_AGENT","ROLE_UNSPECIFIED"):
            raise DeskError(f"Message role {obj['role']!r} invalid", code=2)
        if not obj["parts"]:
            raise DeskError("Message parts must be non-empty", code=2)
        return "message"
    # Task
    for k in ("id","status"):
        if k not in obj:
            raise DeskError(f"Task missing required field {k}", code=2)
    st = obj["status"].get("state") if isinstance(obj["status"], dict) else None
    if st not in A2A_STATE_REV:
        raise DeskError(f"Task status.state {st!r} is not an A2A v1.0 TaskState", code=2)
    for a in obj.get("artifacts", []):
        if not a.get("artifactId") or not a.get("parts"):
            raise DeskError("Artifact needs artifactId and non-empty parts", code=2)
    return "task"

def cmd_a2a(args):
    root = repo_root(args.repo); cfg = load_config(root)
    if args.acmd == "card":
        need_agent(args.agent)
        print(json.dumps(agent_card(args.agent, cfg, root), indent=2)); return 0
    if args.acmd == "export":
        if args.job:
            obj = job_to_task(find_job(root, args.job), root, cfg)
        else:
            obj = {"contextId": cfg["name"], "tasks": [job_to_task(j, root, cfg) for j in find_jobs(root)],
                   "agents": [agent_card(a, cfg, root) for a in cfg["agents"]]}
        out = json.dumps(obj, indent=2) + "\n"
        if args.out:
            atomic_write(Path(args.out), out); print(args.out)
        else:
            print(out, end="")
        return 0
    if args.acmd == "validate":
        obj = json.loads(Path(args.file).read_text() if args.file != "-" else sys.stdin.read())
        print(f"valid A2A {validate_a2a(obj)}"); return 0
    if args.acmd == "import":
        obj = json.loads(Path(args.file).read_text() if args.file != "-" else sys.stdin.read())
        kind = validate_a2a(obj)
        with file_lock(root):
            refuse_conflicts(root)
            if kind == "message":
                meta = obj.get("metadata", {}).get("desk", {})
                text = "\n".join(p.get("text","") for p in obj["parts"])
                a = argparse.Namespace(repo=args.repo, to=meta.get("to") or "all",
                    about=meta.get("about") or "a2a message", from_=meta.get("from") or "a2a",
                    body=text, file=None, no_commit=args.no_commit, push=args.push)
                return cmd_message(a)
            if kind != "task":
                return die("import supports Task and Message; AgentCards go in agents/", code=2)
            meta = obj.get("metadata", {}).get("desk", {})
            status = meta.get("status") or A2A_STATE_REV[obj["status"]["state"]]
            title = meta.get("title") or obj["id"]
            slug = meta.get("slug") or slugify(obj["id"])
            jobs = find_jobs(root); nums = [int(j.id) for j in jobs if j.id.isdigit()]
            nid = f"{(max(nums)+1) if nums else 1:03d}"
            files = meta.get("files", [])
            report = "\n\n".join(p.get("text","") for a in obj.get("artifacts",[]) for p in a["parts"])
            text = (f"# {nid}. {title}\n\nstatus: {status}\nby: {meta.get('by','')}\ntaken-at: {obj['status'].get('timestamp','')}\n"
                    f"owner: {meta.get('owner') or 'either'}\nfiles: {', '.join(files)}\n"
                    f"a2a-id: {obj['id']}\na2a-state: {obj['status']['state']}\n\n## Why\n\nImported A2A Task {obj['id']}.\n\n"
                    f"## Files you may touch\n\n" + "\n".join(f"`{f}`" for f in files) +
                    f"\n\n## Checked, with proof\n\n{report or '- [ ] Checks run, results named'}\n\n## Report\n\n{report}\n")
            path = root / "jobs" / f"{nid}-{slug}.md"
            job = Job.__new__(Job); job.path, job.id, job.slug, job.title = path, nid, slug, title
            job.fields, job.text = {"owner": meta.get("owner") or "either", "files": ", ".join(files)}, text
            write_all([(path, text), (root/"BOARD.md", board_upsert(root, job, status)),
                       (root/"USAGE.md", usage_append(root, "a2a", f"imported Task {obj['id']} as {nid} ({status})"))])
            maybe_commit(root, [path, root/"BOARD.md", root/"USAGE.md"], f"a2a import {obj['id']} as {nid}", args)
            print(path.relative_to(root)); return 0
    return die("unknown a2a command", code=2)


# ---------- main ----------
def main(argv=None):
    p = argparse.ArgumentParser(prog="desk", description="Git-native coordination desk for AI agents",
                                epilog="Exit codes: 0 ok/silent, 1 refusal/check failed, 2 usage/config error, 3 git/push failure, 10 watch wake.")
    p.add_argument("--version", action="version", version=f"desk {__version__}")
    p.add_argument("--repo", default=".", help="desk repo path (default: cwd)")
    sub = p.add_subparsers(dest="cmd", required=True)
    def mut(sp):
        sp.add_argument("--no-commit", action="store_true")
        sp.add_argument("--push", action="store_true")
    sp = sub.add_parser("init"); sp.add_argument("path", nargs="?", default="."); sp.add_argument("--name"); sp.add_argument("--agents"); sp.add_argument("--force", action="store_true"); mut(sp); sp.set_defaults(fn=cmd_init)
    sp = sub.add_parser("job"); jsub = sp.add_subparsers(dest="jcmd", required=True)
    sp2 = jsub.add_parser("new"); sp2.add_argument("slug"); sp2.add_argument("--title", required=True); sp2.add_argument("--owner", default="either"); sp2.add_argument("--files", default=""); sp2.add_argument("--why", default=""); sp2.add_argument("--by", default=""); sp2.add_argument("--open", action="store_true"); mut(sp2); sp2.set_defaults(fn=cmd_job_new)
    sp = sub.add_parser("claim"); sp.add_argument("job"); sp.add_argument("--by", required=True); mut(sp); sp.set_defaults(fn=cmd_claim)
    sp = sub.add_parser("close"); sp.add_argument("job"); g = sp.add_mutually_exclusive_group(required=True); g.add_argument("--done", action="store_true"); g.add_argument("--blocked", action="store_true"); sp.add_argument("--report-file"); sp.add_argument("--report"); sp.add_argument("--by", default=""); mut(sp); sp.set_defaults(fn=cmd_close)
    sp = sub.add_parser("message"); sp.add_argument("--to", required=True); sp.add_argument("--about", required=True); sp.add_argument("--from", dest="from_", required=True); sp.add_argument("--body", default=""); sp.add_argument("--file"); mut(sp); sp.set_defaults(fn=cmd_message)
    sp = sub.add_parser("approve"); sp.add_argument("--quote", required=True); sp.add_argument("--scope", required=True); sp.add_argument("--by", default="", help="recording agent (record is addressed to them only)"); mut(sp); sp.set_defaults(fn=cmd_approve)
    sp = sub.add_parser("board"); sp.add_argument("--json", action="store_true"); sp.set_defaults(fn=cmd_board)
    sp = sub.add_parser("status"); sp.add_argument("--json", action="store_true"); sp.set_defaults(fn=cmd_board)
    sp = sub.add_parser("check"); sp.add_argument("--json", action="store_true"); sp.set_defaults(fn=cmd_check)
    sp = sub.add_parser("handoff"); sp.add_argument("--by", default=""); mut(sp); sp.set_defaults(fn=cmd_handoff)
    sp = sub.add_parser("a2a"); asub = sp.add_subparsers(dest="acmd", required=True)
    sp2 = asub.add_parser("export"); sp2.add_argument("job", nargs="?"); sp2.add_argument("--out"); sp2.set_defaults(fn=cmd_a2a)
    sp2 = asub.add_parser("import"); sp2.add_argument("file"); mut(sp2); sp2.set_defaults(fn=cmd_a2a)
    sp2 = asub.add_parser("card"); sp2.add_argument("--agent", required=True); sp2.set_defaults(fn=cmd_a2a)
    sp2 = asub.add_parser("validate"); sp2.add_argument("file"); sp2.set_defaults(fn=cmd_a2a)
    sp = sub.add_parser("watch"); sp.add_argument("--agent", default=""); sp.add_argument("--interval", type=int, default=60); sp.add_argument("--once", action="store_true"); sp.add_argument("--dry-run", action="store_true"); sp.add_argument("--json", action="store_true"); sp.add_argument("--trigger", choices=["webhook","routine","pr-comment"]); sp.set_defaults(fn=cmd_watch)
    args = p.parse_args(argv)
    try:
        if args.cmd in ("job", "claim", "close", "message", "approve", "handoff"):
            root = repo_root(args.repo)
            with file_lock(root):
                refuse_conflicts(root)
                return args.fn(args)
        return args.fn(args)
    except DeskError as e:
        return die(str(e), code=e.code)
    except LookupError as e:
        return die(str(e), code=1)
    except FileNotFoundError as e:
        return die(f"{e.filename or e}: no such file; check the path and retry", code=2)
    except RuntimeError as e:
        return die(f"{e}\nHint: run `desk check`; if Git rejected a push, pull --rebase and retry — never force-push.", code=3)

if __name__ == "__main__":
    sys.exit(main())
