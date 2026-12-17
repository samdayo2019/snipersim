# 3D memory study conventions

Read `AGENTS.md` first. It maps the docs and states the study and its reference readings. Every
change follows `docs/review`. The owner's settled calls are in `docs/decisions`. The plan, with
the step in progress and every detour, is `docs/plan`.

## Hard rules
- NEVER hardcode a physical or timing number. Memory numbers come from memory3d output or a cited
  datasheet; CPU numbers come from a Sniper config file. A missing number: stop and ask.
- Compare only like for like. Two runs compared differ in the one thing under study (same L3,
  mesh, controllers, refresh, instruction count), or the difference is stated beside the number.
- A result is read only from a run whose job.json is ok: the roi-end snapshot is in its stats
  database, its log has the `[SNIPER] Simulated` line and no abort before the ROI end
  (tools/memory3d_sweep.py verdict, owner 2026-12-17). run-sniper exits 0 after some crashes;
  check the log too.
- Every run is pinned with taskset and sets `general/num_host_cores` (docs/machine PINNING). Stay inside
  the core budget in docs/machine.
- One tree: this repository, built on rsgvm19 (docs/running BUILD). No copies of it elsewhere.
  Every run uses a binary built from a commit.
- Every detour is written into docs/plan the moment it is found (owner, 2026-12-14).
- Checks are never weakened. A waiver is stated every time it is used.
- Never accept the rsgvm20 SSH host key without asking the owner.
- Stuck more than 30 minutes on a modeling question: write the owner a short question.

## Style
- `docs/style` for code, tests and comments; `docs/prose` for docs and commit messages.
