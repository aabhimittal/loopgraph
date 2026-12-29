"""Entry point for all loopgraph hooks: hook.py start|guard|failure|gate"""
import json, os, pathlib, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core

def out(obj):
    print(json.dumps(obj)); sys.exit(0)

def deny(why):
    out({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                "permissionDecisionReason": "loopgraph: " + why}})

def call_key(p, root):
    raw = json.dumps([p.get("tool_name"), p.get("tool_input")], sort_keys=True)
    return core.sha((raw + core.fingerprint(root)).encode())[:16]

def start(p, root, cfg):
    with core.session(p.get("session_id")) as st:
        if "baseline" not in st:  # resume and compact keep the original baseline
            st.update(baseline=core.protected_now(root, cfg), passed_fp=core.fingerprint(root), attempts=0, fails={})
    ids = ", ".join(c["id"] for c in cfg["criteria"])
    note = "" if core.trusted(root) else " The gate is OFF until the user runs `lg trust`."
    out({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext":
        f"loopgraph: when you stop after changing files, these checks run: {ids}.{note} "
        "Existing protected tests are read-only; adding new tests is fine. "
        "Use the loopgraph:route skill before multi-file or risky changes."}})

def guard(p, root, cfg):
    tool, ti = p.get("tool_name"), p.get("tool_input") or {}
    with core.session(p.get("session_id")) as st:
        base, fails = st.get("baseline", {}), st.get("fails", {})
    if tool == "Bash" and re.search(r"\blg(?:\.py)?\s+(trust|accept|on|off)\b", ti.get("command", "")):
        deny("only the user may run this command, from their own terminal.")
    if tool != "Bash" and os.environ.get("LG_ALLOW_TEST_EDITS") != "1":
        path = pathlib.Path(ti.get("file_path") or ti.get("notebook_path") or "")
        path = path if path.is_absolute() else pathlib.Path(p.get("cwd") or root) / path
        try:
            rel = path.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            rel = None
        if rel in base:
            deny(f"{rel} is a protected acceptance check. Fix the code, or ask the user to change it.")
    if fails and fails.get(call_key(p, root), 0) >= 3:
        deny("this exact call failed 3 times with no file change in between. Change approach or ask the user.")

def failure(p, root, cfg):
    if p.get("is_interrupt"):
        return
    with core.session(p.get("session_id")) as st:
        k = call_key(p, root); f = st.setdefault("fails", {})
        f[k] = f.get(k, 0) + 1
    ti = p.get("tool_input") or {}
    what = str(ti.get("command") or ti.get("file_path") or "")
    core.trace(root, "tool_failure", session=p.get("session_id"), tool=p.get("tool_name"),
               what=core.redact(what)[:200], error=core.redact(str(p.get("error", "")))[-400:])

def gate(p, root, cfg):
    sid = p.get("session_id")
    with core.session(sid) as st:
        if not core.trusted(root):
            first = not st.get("warned"); st["warned"] = True
            snap = None
        else:
            if not p.get("stop_hook_active"):
                st["attempts"] = 0  # a new user turn gets a fresh retry budget
            snap = dict(st)
    if snap is None:
        if first: out({"systemMessage": f"loopgraph: gate is off. Review {core.CONFIG}, then run `lg trust`."})
        return
    limit = int(os.environ.get("LG_MAX_GATE_RETRIES", "3"))
    if core.fingerprint(root) == snap.get("passed_fp"):
        return
    if snap.get("attempts", 0) >= limit:
        out({"systemMessage": f"loopgraph: checks still failing after {limit} retries. The work is NOT verified."})
    bad = core.verify(root, cfg, snap.get("baseline", {}))  # slow: the session lock is not held here
    if bad and bad[0].startswith("TAMPER"):
        bad[0] += f"\nRestore them. If the change was intended, the USER can run: lg accept {sid}"
    core.trace(root, "gate", session=sid, ok=not bad, failed=[b.split(":")[0][:60] for b in bad])
    with core.session(sid) as st:
        if not bad:
            st.update(passed_fp=core.fingerprint(root), attempts=0)
            return
        st["attempts"] = st.get("attempts", 0) + 1
    print(core.redact("\n".join(bad))[-4000:], file=sys.stderr); sys.exit(2)

if __name__ == "__main__":
    if core.disabled(): sys.exit(0)
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        sys.exit(0)
    root = core.repo_root(payload.get("cwd"))
    cfg = core.config(root) if root else None
    if cfg:
        {"start": start, "guard": guard, "failure": failure, "gate": gate}[sys.argv[1]](payload, root, cfg)
