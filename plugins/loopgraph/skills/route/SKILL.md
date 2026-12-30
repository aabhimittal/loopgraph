---
name: route
description: Pick the cheapest workflow tier that can prove a coding task is done. Use before multi-file, risky, long-running or recurring work.
---
State the tier in one line, then act.

- T0 Question, review or plan with no edits: answer directly.
- T1 Small, clear edit: make it. The Stop gate verifies it.
- T2 One end state that a command can prove, likely to need several attempts: give the user this line to paste:
  `/goal <command> exits 0 and <constraint>; print the command's final output; or stop after 15 turns`
- T3 Auth, money, migrations or concurrency, or T2 failed twice: suggest `/loopgraph:diamond <task>`.
- T4 Waiting or recurring work: suggest `/loop <interval> <prompt>`, or a cloud scheduled task if it must outlive this session.

Choose the lower tier when unsure. If no command can prove success, ask for one before suggesting T2 or T3.
File count alone is not a reason for T3: a wide mechanical rename is T1 or T2.
