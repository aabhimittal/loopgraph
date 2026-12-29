# loopgraph

A Claude Code plugin that makes verified work the default. When Claude stops after changing files, a Stop hook runs
your repo's own checks and sends any failure back. If nothing changed, nothing runs. It is a guardrail, not a sandbox:
CI stays the final authority.

Needs Python 3.10+, git, and jq (for `lg-run`). macOS or Linux only.

## Install

Inside Claude Code, once per machine (choose user scope):

    /plugin install loopgraph --marketplace aabhimittal/loopgraph

In your shell, once per machine:

    git clone https://github.com/aabhimittal/loopgraph ~/src/loopgraph
    export PATH="$HOME/src/loopgraph/plugins/loopgraph/scripts:$PATH"   # add to your shell profile

Once per repo:

    lg init      # creates .claude/workflow/eval.json and .claude/loop.md
    $EDITOR .claude/workflow/eval.json
    lg check     # must pass before you switch the gate on
    lg trust     # approves this exact version of eval.json

`lg off` disables every hook, `lg on` restores them, `lg report` summarizes the traces.

## Tiers

| Tier | Use when | Mechanism |
|---|---|---|
| T0 | Question, review, plan | Normal turn |
| T1 | Small, clear change | Edit, then the Stop gate (3 retries) |
| T2 | One end state a command can prove | `/goal` plus the gate, or `lg-run` unattended |
| T3 | Auth, money, migrations, concurrency | `/loopgraph:diamond <task>` |
| T4 | Waiting or recurring work | `/loop` or a cloud scheduled task |

When unsure, go lower.

## Known gaps

- Trust is tied to the repo path, so a session started in a separate git worktree has the gate off until you run
  `lg trust` there.
- Bash can still write to `~/.claude/loopgraph`, and a quoted `"lg" trust --yes` gets past the command check. Use Claude
  Code's sandbox for untrusted work.

## Develop

    python3 -m pytest -q
    claude plugin validate --strict . && claude plugin validate --strict plugins/loopgraph

Design, requirements, security limits and milestones are in [SPEC.md](SPEC.md).
Its Appendix A is the original source; the files in this repo have since changed.
