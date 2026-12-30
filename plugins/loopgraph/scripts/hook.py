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
            st.update(baseline=core.protected_now(root, cfg), root=str(root), passed=[core.fingerprint(root)], attempts={}, fails={})
    ids = ", ".join(c["id"] for c in cfg["criteria"])
    note = "" if core.trusted(root) else " The gate is OFF until the user runs `lg trust`."
    out({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext":
        f"loopgraph: when you stop after changing files, these checks run: {ids}.{note} "
        "Existing protected tests are read-only; adding new tests is fine. "
        "Use the loopgraph:route skill before multi-file or risky changes."}})

def target(p):
    ti = p.get("tool_input") or {}
    return (pathlib.Path(p.get("cwd") or os.getcwd()) / (ti.get("file_path") or ti.get("notebook_path") or "")).resolve()

def guard_state(p):
    """Applies in every directory: this folder decides which checks are trusted."""
    if p.get("tool_name") != "Bash" and any(d.exists() and d.samefile(core.home()) for d in target(p).parents):
        deny("only the user may change loopgraph's own state.")
    if p.get("tool_name") == "Bash" and re.search(r"\blg(?:\.py)?\s+(trust|accept|on|off)\b", (p.get("tool_input") or {}).get("command", "")):
        deny("only the user may run this command, from their own terminal.")

def guard(p, root, cfg):
    with core.session(p.get("session_id")) as st:
        base = core.baseline(st, root)
    if p.get("tool_name") != "Bash" and os.environ.get("LG_ALLOW_TEST_EDITS") != "1":
        try:
            rel = target(p).relative_to(root.resolve()).as_posix()
        except ValueError:
            rel = None
        if rel in base:
            deny(f"{rel} is a protected acceptance check. Fix the code, or ask the user to change it.")

def stuck(p, root):
    with core.session(p.get("session_id")) as st:
        fails = st.get("fails", {})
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
    """Return None, or (exit code, text): 2 blocks the stop, 0 only tells the user."""
    sid, key = p.get("session_id"), str(root)
    with core.session(sid) as st:
        approved = core.baseline(st, root).get(core.CONFIG)
        tampered = (approved and core.file_hash(root / core.CONFIG) != approved and core.trusted(root, approved)
                    and os.environ.get("LG_ALLOW_TEST_EDITS") != "1")
        if not tampered and not (cfg and core.trusted(root)):
            first = key not in st.setdefault("warned", []); st["warned"] += [key] * first
            snap = None
        else:
            if not p.get("stop_hook_active"):
                st.setdefault("attempts", {})[key] = 0  # a new user turn gets a fresh retry budget
            snap = dict(st)
    if snap is None:
        return (0, f"loopgraph: gate is off in {root}. Review {core.CONFIG}, then run `lg trust`.") if first else None
    limit = int(os.environ.get("LG_MAX_GATE_RETRIES", "3"))
    if not tampered and core.fingerprint(root) in snap.get("passed", []):
        return
    if snap.get("attempts", {}).get(key, 0) >= limit:
        return 0, f"loopgraph: checks still failing in {root} after {limit} retries. The work is NOT verified."
    if tampered:  # never run commands from the changed file
        bad = [f"TAMPER: {core.CONFIG} was changed or deleted during this session"]
    else:
        bad = core.verify(root, cfg, core.baseline(snap, root))  # slow: the session lock is not held here
    if bad and bad[0].startswith("TAMPER"):
        bad[0] += f"\nRestore them. If the change was intended, the USER can run in {root}: lg accept {sid}"
    core.trace(root, "gate", session=sid, ok=not bad, failed=[b.split(":")[0][:60] for b in bad])
    with core.session(sid) as st:
        tries = st.setdefault("attempts", {})
        tries[key] = tries.get(key, 0) + 1 if bad else 0
        if not bad:
            st["passed"] = [*st.get("passed", []), core.fingerprint(root)]
            return
    return 2, core.redact("\n".join(bad))[-4000:]

if __name__ == "__main__":
    if core.disabled(): sys.exit(0)
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        sys.exit(0)
    event = sys.argv[1]
    if event == "guard": guard_state(payload)
    here = core.repo_root(payload.get("cwd"))
    roots = [here] if here and core.config(here) else []
    # the session's own repo still counts after a `cd` elsewhere or a deleted eval.json
    saved = core.load(core.state_path(payload.get("session_id")), {}).get("root")
    if event != "start" and saved and pathlib.Path(saved).is_dir() and pathlib.Path(saved) not in roots:
        roots.append(pathlib.Path(saved))
    if event == "gate":
        found = [r for r in (gate(payload, root, core.config(root)) for root in reversed(roots)) if r]
        text = "\n".join(t for _, t in found)
        if any(code for code, _ in found):
            print(text, file=sys.stderr); sys.exit(2)
        if text: out({"systemMessage": text})
    elif event == "guard":
        for root in roots: guard(payload, root, core.config(root))
        if roots: stuck(payload, roots[0])
    elif roots:
        {"start": start, "failure": failure}[event](payload, roots[0], core.config(roots[0]))
