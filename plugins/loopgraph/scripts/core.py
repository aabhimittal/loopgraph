"""Shared logic for loopgraph hooks and CLI. Standard library only."""
import contextlib, fcntl, hashlib, json, os, pathlib, re, signal, subprocess, time

CONFIG = ".claude/workflow/eval.json"
TOTAL_BUDGET_S = 840  # must stay below the Stop hook timeout (900 s)
STARTED = time.monotonic()  # one hook call may verify two roots; they share the budget

def home():
    d = pathlib.Path(os.environ.get("LOOPGRAPH_HOME", pathlib.Path.home() / ".claude/loopgraph"))
    d.mkdir(parents=True, exist_ok=True)
    return d

def disabled():
    return os.environ.get("LOOPGRAPH_DISABLE") == "1" or (home() / "KILL").exists()

def sha(b):
    return hashlib.sha256(b).hexdigest()

def git(root, *args):
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, timeout=30)
    return r.stdout if r.returncode == 0 else None

def repo_root(cwd):
    out = git(cwd or os.getcwd(), "rev-parse", "--show-toplevel")
    return pathlib.Path(out.decode().strip()) if out else None

def file_hash(p):
    try:
        return sha(p.read_bytes())
    except OSError:
        return None

def untracked(root):
    out = git(root, "ls-files", "-o", "--exclude-standard", "-z") or b""
    return [f for f in out.decode(errors="replace").split("\0") if f]

def fingerprint(root):
    """Changes when HEAD, a tracked file, or an untracked file's content changes."""
    h = hashlib.sha256()
    h.update(git(root, "rev-parse", "HEAD") or b"no-head")
    h.update(git(root, "diff", "HEAD", "--binary") or b"")
    for f in sorted(untracked(root)):
        h.update(f.encode() + b"\0" + (file_hash(root / f) or "").encode())
    return h.hexdigest()

def glob_match(path, pattern):
    """`**/` spans zero or more directories; `*` stays inside one directory."""
    rx, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i): rx += "(?:.*/)?"; i += 3
        elif pattern.startswith("**", i): rx += ".*"; i += 2
        elif pattern[i] == "*": rx += "[^/]*"; i += 1
        elif pattern[i] == "?": rx += "[^/]"; i += 1
        else: rx += re.escape(pattern[i]); i += 1
    return re.fullmatch(rx, path) is not None

def load(p, default):
    try:
        return json.loads(pathlib.Path(p).read_text())
    except (OSError, ValueError):
        return default

def save(p, obj):
    p = pathlib.Path(p); p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(obj)); tmp.replace(p)

def config(root):
    return load(root / CONFIG, None)

def protected_now(root, cfg):
    """Hashes of protected files that exist now. New tests are not in this map."""
    tracked = (git(root, "ls-files", "-z") or b"").decode(errors="replace").split("\0")
    pats = cfg.get("protected_globs", [])
    names = [f for f in tracked + untracked(root) if f and any(glob_match(f, g) for g in pats)]
    return {f: file_hash(root / f) for f in {*names, CONFIG} if (root / f).exists()}

# --- trust: eval.json holds shell commands, so a cloned repo must not run them unapproved
def trust_key(root, h=None):
    return f"{root}|{h or file_hash(root / CONFIG)}"

def trusted(root, h=None):
    return os.environ.get("LG_TRUST_EVAL") == "1" or trust_key(root, h) in load(home() / "trust.json", [])

# --- per-session state
def state_path(sid):
    return home() / "state" / (re.sub(r"[^A-Za-z0-9_-]", "_", sid or "none") + ".json")

@contextlib.contextmanager
def session(sid):
    p = state_path(sid); p.parent.mkdir(parents=True, exist_ok=True)
    with open(p.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        st = load(p, {})
        yield st
        save(p, st)

def baseline(st, root):
    """What `lg accept` recorded for this repo, else what existed at session start."""
    return st.get("accepted", {}).get(str(root), st.get("baseline", {}))

SECRETS = [
    r"AKIA[0-9A-Z]{16}", r"gh[pousr]_[A-Za-z0-9]{36,}", r"sk-[A-Za-z0-9_-]{20,}",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)",
    r"(?i)(?:secret|token|passw(?:or)?d|api[_-]?key)[\"']?\s*[:=]\s*[\"']?[^\s\"',]+",
]
def redact(s):
    for p in SECRETS:
        s = re.sub(p, "[REDACTED]", s)
    return s

def trace(root, event, **kw):
    d = home() / "traces"; d.mkdir(parents=True, exist_ok=True)
    rec = {"ts": int(time.time()), "repo": root.name, "event": event, **kw}
    with open(d / f"{sha(str(root).encode())[:12]}.jsonl", "a") as f:
        f.write(json.dumps(rec) + "\n")

def run_cmd(cmd, cwd, timeout):
    """Run in its own process group so a timeout also kills child processes."""
    p = subprocess.Popen(cmd, shell=True, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, start_new_session=True)
    try:
        out, _ = p.communicate(timeout=timeout)
        return p.returncode, out.decode(errors="replace")
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL); p.communicate()
        return 124, f"timed out after {timeout:.0f}s"

def verify(root, cfg, baseline):
    """Return a list of problems. Empty means pass."""
    bad = []
    if os.environ.get("LG_ALLOW_TEST_EDITS") != "1":
        hit = sorted(f for f, h in baseline.items() if file_hash(root / f) != h)
        if hit:
            bad.append("TAMPER: protected files changed or deleted: " + ", ".join(hit[:5]))
    lines, deadline = cfg.get("max_output_lines", 15), STARTED + TOTAL_BUDGET_S
    for c in cfg["criteria"]:
        left = deadline - time.monotonic()
        code, out = run_cmd(c["cmd"], root, min(c.get("timeout_s", 300), left)) if left > 1 else (124, "gate time budget spent")
        if code != 0 and c.get("required", True):
            bad.append(f"FAIL {c['id']} (exit {code}):\n" + "\n".join(out.strip().splitlines()[-lines:]))
    return bad
