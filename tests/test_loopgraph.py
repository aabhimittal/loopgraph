import json, os, pathlib, subprocess, sys, time, pytest
S = pathlib.Path(__file__).parents[1] / "plugins/loopgraph/scripts"
sys.path.insert(0, str(S)); import core

def sh(cwd, *a): subprocess.run(a, cwd=cwd, check=True, capture_output=True)
@pytest.fixture
def r(tmp_path, monkeypatch):
    monkeypatch.setenv("LOOPGRAPH_HOME", str(tmp_path / "home"))
    d = tmp_path / "repo"; (d / "tests").mkdir(parents=True); (d / ".claude/workflow").mkdir(parents=True)
    (d / "app.txt").write_text("good\n"); (d / "tests/t.txt").write_text("spec\n")
    (d / core.CONFIG).write_text(json.dumps({"version": 1, "criteria": [{"id": "unit", "cmd": "echo x >> ../runs; grep -q good app.txt"}], "protected_globs": ["tests/**"]}))
    sh(d, "git", "init", "-q"); sh(d, "git", "add", "-A"); sh(d, "git", "-c", "user.name=a", "-c", "user.email=a@b", "commit", "-qm", "x")
    subprocess.run([str(S / "lg"), "trust", "--yes"], cwd=d, check=True, capture_output=True)
    return d
def hook(d, ev, env=None, **kw):
    p = subprocess.run([sys.executable, str(S / "hook.py"), ev], input=json.dumps({"session_id": "s", "cwd": str(d), **kw}),
                       capture_output=True, text=True, env={**os.environ, **(env or {})})
    return p.returncode, p.stdout, p.stderr
def runs(d): p = d.parent / "runs"; return len(p.read_text().split()) if p.exists() else 0
def edit(d, f, **k): return hook(d, "guard", tool_name="Edit", tool_input={"file_path": str(d / f)}, **k)

def test_question_only_session_runs_nothing(r):
    hook(r, "start"); assert hook(r, "gate")[0] == 0 and runs(r) == 0
def test_blocks_then_passes_then_skips(r):
    hook(r, "start"); (r / "app.txt").write_text("bad"); c, _, e = hook(r, "gate"); assert c == 2 and "FAIL unit" in e
    (r / "app.txt").write_text("good!"); assert hook(r, "gate", stop_hook_active=True)[0] == 0
    n = runs(r); assert hook(r, "gate")[0] == 0 and runs(r) == n
def test_retry_cap_and_reset(r):
    hook(r, "start"); (r / "app.txt").write_text("bad")
    assert [hook(r, "gate", stop_hook_active=i > 0)[0] for i in range(4)] == [2, 2, 2, 0]
    assert hook(r, "gate", stop_hook_active=False)[0] == 2
def test_untracked_edit_and_commit_are_seen(r):
    (r / "new.txt").write_text("1"); a = core.fingerprint(r); (r / "new.txt").write_text("2"); assert core.fingerprint(r) != a
    hook(r, "start"); (r / "app.txt").write_text("bad"); sh(r, "git", "-c", "user.name=a", "-c", "user.email=a@b", "commit", "-qam", "y")
    assert hook(r, "gate")[0] == 2
def test_protected_tests(r):
    hook(r, "start"); assert '"deny"' in edit(r, "tests/t.txt")[1] and '"deny"' in edit(r, core.CONFIG)[1]
    assert '"deny"' in hook(r, "guard", tool_name="Write", tool_input={"file_path": "tests/../tests/t.txt"})[1]
    assert edit(r, "tests/new_test.txt")[1] == "" and edit(r, "app.txt")[1] == ""
    assert edit(r, "tests/t.txt", env={"LG_ALLOW_TEST_EDITS": "1"})[1] == ""
    (r / "tests/t.txt").write_text("weaker"); assert "TAMPER" in hook(r, "gate")[2]
def test_new_test_file_is_allowed(r):
    hook(r, "start"); (r / "tests/new.txt").write_text("n"); assert hook(r, "gate")[0] == 0
def test_stuck_only_without_changes(r):
    hook(r, "start"); k = dict(tool_name="Bash", tool_input={"command": "npm test"})
    for _ in range(3): hook(r, "failure", error="Exit code 1", **k)
    assert '"deny"' in hook(r, "guard", **k)[1]
    (r / "app.txt").write_text("good v2"); assert hook(r, "guard", **k)[1] == ""
def test_untrusted_repo_never_executes(r):
    p = r / core.CONFIG; p.write_text(p.read_text().replace("grep", "touch ../pwned; grep")); hook(r, "start"); (r / "app.txt").write_text("bad")
    c, o, _ = hook(r, "gate"); assert c == 0 and "gate is off" in o and not (r.parent / "pwned").exists()
def test_claude_cannot_trust(r):
    assert '"deny"' in hook(r, "guard", tool_name="Bash", tool_input={"command": "cd x && lg trust --yes"})[1]
def test_redaction_in_traces(r):
    hook(r, "failure", tool_name="Bash", tool_input={"command": 'curl -d \'{"password": "hunter2"}\''}, error="AKIAABCDEFGHIJKLMNOP")
    t = "".join(f.read_text() for f in (r.parent / "home/traces").iterdir()); assert "hunter2" not in t and "AKIAABCD" not in t
def test_kill_switch(r):
    hook(r, "start"); (r / "app.txt").write_text("bad"); (r.parent / "home/KILL").touch(); assert hook(r, "gate")[0] == 0
def test_timeout_kills_children(tmp_path):
    t = time.time(); assert core.run_cmd("sleep 30 & sleep 30", tmp_path, 1)[0] == 124 and time.time() - t < 5
def test_globs():
    assert core.glob_match("a.snap", "**/*.snap") and core.glob_match("x/y/a.snap", "**/*.snap") and core.glob_match("tests/a/b", "tests/**")
    assert not core.glob_match("src/tests.py", "tests/**")
def test_context_is_short_and_gate_is_fast(r):
    assert len(json.loads(hook(r, "start")[1])["hookSpecificOutput"]["additionalContext"]) < 600
    t = time.time(); hook(r, "gate"); assert time.time() - t < .3
def test_changed_or_deleted_eval_json_blocks(r):
    p = r / core.CONFIG; hook(r, "start"); old = p.read_text(); p.write_text(old.replace("grep", "touch ../pwned; grep"))
    c, _, e = hook(r, "gate"); assert c == 2 and "TAMPER" in e and not (r.parent / "pwned").exists()
    c, _, e = hook(r, "gate", {"LG_TRUST_EVAL": "1"}); assert c == 2 and "TAMPER" in e and not (r.parent / "pwned").exists()
    p.unlink(); c, _, e = hook(r, "gate"); assert c == 2 and "TAMPER" in e
    subprocess.run([str(S / "lg"), "accept", "s"], cwd=r, check=True, capture_output=True); assert hook(r, "gate")[0] == 0
def test_config_edit_in_never_trusted_repo_does_not_block(r):
    (r.parent / "home/trust.json").unlink(); hook(r, "start"); (r / core.CONFIG).write_text("{}")
    hook(r, "guard", tool_name="Bash", tool_input={"command": "ls"}); (r / core.CONFIG).unlink(); assert hook(r, "gate")[0] == 0
def test_gate_runs_when_cwd_left_the_repo(r):
    hook(r, "start"); out = str(r.parent); assert hook(r, "gate", cwd=out)[0] == 0 and runs(r) == 0
    (r / "app.txt").write_text("bad"); c, _, e = hook(r, "gate", cwd=out); assert c == 2 and "FAIL unit" in e
    assert '"deny"' in edit(r, "tests/t.txt", cwd=out)[1]
def test_moving_to_a_worktree_covers_both(r):
    wt = r.parent / "wt"; hook(r, "start"); sh(r, "git", "worktree", "add", "-q", str(wt)); (wt / "app.txt").write_text("bad")
    c, o, _ = hook(wt, "gate"); assert c == 0 and "gate is off" in o
    c, _, e = hook(wt, "gate", {"LG_TRUST_EVAL": "1"}); assert c == 2 and "FAIL unit" in e
    (wt / "app.txt").write_text("good"); (r / "app.txt").write_text("bad"); assert hook(wt, "gate")[0] == 2
def test_state_folder_is_write_protected(r):
    h = r.parent / "home"; (r / "link").symlink_to(h)
    for f in (h / "trust.json", h / "KILL", r / "link/KILL", r / "../home/state/s.json"):
        for cwd in (r, r.parent): assert '"deny"' in hook(r, "guard", tool_name="Write", tool_input={"file_path": str(f)}, cwd=str(cwd), env={"LG_ALLOW_TEST_EDITS": "1"})[1]
def worktree(r):
    wt = r.parent / "wt"; sh(r, "git", "worktree", "add", "-q", str(wt)); return wt
def test_untrusted_start_repo_does_not_hide_a_failing_trusted_one(r):
    wt = worktree(r); (r.parent / "home/trust.json").unlink(); hook(r, "start")
    subprocess.run([str(S / "lg"), "trust", "--yes"], cwd=wt, check=True, capture_output=True); (wt / "app.txt").write_text("bad")
    c, _, e = hook(wt, "gate"); assert c == 2 and "FAIL unit" in e and "gate is off" in e
def test_retries_are_counted_per_repo(r):
    wt = worktree(r); hook(r, "start"); k = {"LG_TRUST_EVAL": "1"}
    for d in (r, wt): (d / "app.txt").write_text("bad")
    assert [hook(wt, "gate", k, stop_hook_active=i > 0)[0] for i in range(4)] == [2, 2, 2, 0]
def test_lg_trust_is_denied_outside_any_repo(r):
    assert '"deny"' in hook(r.parent, "guard", tool_name="Bash", tool_input={"command": f"cd {r} && lg trust --yes"})[1]
def test_start_repo_tests_stay_protected_from_another_repo(r):
    wt = worktree(r); hook(r, "start"); assert '"deny"' in edit(r, "tests/t.txt", cwd=str(wt))[1]
def test_accept_only_affects_the_repo_it_ran_in(r):
    wt = worktree(r); hook(r, "start"); (wt / "tests/t.txt").write_text("weaker"); (r / "tests/t.txt").write_text("weaker")
    subprocess.run([str(S / "lg"), "accept", "s"], cwd=wt, check=True, capture_output=True); assert "TAMPER" in hook(r, "gate")[2]
    subprocess.run([str(S / "lg"), "accept", "s"], cwd=r, check=True, capture_output=True); assert hook(r, "gate")[0] == 0

def diamond(tmp_path, plan):
    """Run the real workflow with canned agent replies. Returns its result and every prompt it sent."""
    src = (S.parent / "workflows/diamond.js").read_text().replace("export const meta", "const meta")
    build, ok = {"branch": "b", "base_sha": "aaa", "head_sha": "bbb"}, {"pass": True, "findings": []}
    (tmp_path / "d.mjs").write_text(f"""
const sent = [], replies = {json.dumps({"Plan": plan, "Build": build, "Verify": ok})}
const agent = async (prompt, o) => {{ sent.push({{ phase: o.phase, prompt, schema: o.schema }}); return replies[o.phase] }}
const run = async (args, phase, log, parallel) => {{ {src} }}
const result = await run('fix mean', () => {{}}, () => {{}}, fs => Promise.all(fs.map(f => f())))
console.log(JSON.stringify({{ result, sent }}))""")
    p = subprocess.run(["node", str(tmp_path / "d.mjs")], capture_output=True, text=True); assert p.returncode == 0, p.stderr
    return json.loads(p.stdout).values()

def test_diamond_plans_checks_for_the_fix_and_for_what_already_works(tmp_path):
    result, sent = diamond(tmp_path, {"slug": "s", "plan": "p", "acceptance": ["test-the-fix"], "still_works": ["test-old-use"]})
    assert result["status"] == "VERIFIED" and {"acceptance", "still_works"} <= set(sent[0]["schema"]["required"])
    for s in sent[1:]: assert "test-the-fix" in s["prompt"] and "test-old-use" in s["prompt"], s["phase"]
    assert [s["phase"] for s in sent] == ["Plan", "Build", "Verify", "Verify"]

def test_diamond_stops_before_building_when_no_check_can_prove_the_work(tmp_path):
    result, sent = diamond(tmp_path, {"slug": "s", "plan": "p", "acceptance": [], "still_works": []})
    assert result["status"] == "ERROR" and "check" in result["reason"] and len(sent) == 1
