# AGENTS.md

This file is a map for agents working on the 3D-stacked main memory study in this Sniper tree.
Each file in `docs/` covers one part of the work and is short enough to read whole. Read the file
covering a part before changing it. The code is the truth; a doc that disagrees with the code is a
bug to fix.

    docs/style           how to write code, tests and comments. Read first.
    docs/prose           how to write prose and commit messages. Read first.
    docs/review          how to make, measure and judge one change. Read first.
    docs/plan            the steps of the study, the one in progress, and the detours taken.
    docs/decisions       settled calls. Never reopen one.
    docs/rationale       why each settled call was made: reasons, rejected options, evidence.
    docs/machine         working on rsgvm19, a machine others share
    docs/running         the build, the sweeps, the reference set, and where results live
    docs/changelog       append-only history of the study: what changed and why

`reports/` holds pending problems, one file an item, ordered by name. A file names the problem,
the evidence, the failing case and the fix, and is deleted when the fix lands. `CHANGELOG` at the
root is upstream Sniper's release history; the study's history is `docs/changelog`.
README.memory3d.md describes the memory3d bridge. `study/` holds each sweep's definition
(run.sh) and summaries in git; its job directories are not tracked. memory3d is the submodule
repos/memory3d.

THE STUDY

The study measures what 100 mm2 of 3D-stacked main memory, placed over the CPU, gives agentic CPU
workloads: how bandwidth density, bit density (capacity) and latency each change performance, and
which parts of a conventional CPU stop that memory from being used. Sniper runs the CPU;
memory3d (repos/memory3d) supplies each memory design; tools/memory3d_sniper.py joins them.

There is no target number. A result is a measured change in speedup, latency, bandwidth or IPC
that is attributed to one cause: a memory property (capacity, bandwidth, latency) or one CPU
limit removed (docs/plan). Every report states what it measured against the reference readings
below and what changed.

THE REFERENCE READINGS

Load sweep, codex_sandbox on N cores, 1 MB NUCA slice a tile, against DDR5-4800 with 8
controllers (study/loadsweep-100mm2, dash/loads.csv):

    agents  DDR5 latency  DDR5 GB/s  fast-design latency  fast-design speedup
    8       63 ns         163        7-15 ns              1.37-1.38x
    16      90 ns         229        7-15 ns              1.46x
    32      167 ns        295        7-15 ns              1.26x
    64      361 ns        301        7-15 ns              1.36-1.39x

At 64 agents two slow designs pass the fast ones: tsv_16384k_df6f3a13_mat_bus_bottom 1.62x,
hybrid_bond_vbl_p128_c512_t1_a4 1.43x.

IN QUESTION (reports/009): every load-sweep window ended when each copy had run once, not at
the asked count. 8 to 32 agents: one pass each, cold caches. 64 agents: ddr5x8 and df6f3a13
one pass (337M, 375M), ea9b4d7e and hybrid_bond_vbl 3200M. The 64-agent row and the "slow
designs pass the fast ones" reading compare unlike windows.

Single agent, 23 traces, 15 designs (study/isoarea-100mm2, results-traces.csv):
fast designs 1.13-1.18x, slow designs 0.76-0.80x over DDR5 with 1 controller.
At 64 agents on tsv_16384k_ea9b4d7e_h_tree_bottom the mesh, not the memory, limits the chip:
packet delay 23.5 ns, of which 23.1 ns queues at link inputs; IPC a core 0.35 (1.57 at 8 agents).

These readings predate commit 5cb24ce, which drops the barrier lag at roi-begin from global.time
(reports/010): 0.1-0.3% of a load-sweep window, 0-3.1% of a single-agent trace; per-design means
move under 0.2%, and the readings stand.
