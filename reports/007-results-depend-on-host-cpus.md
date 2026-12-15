# Results depend on how many host CPUs a run gets

Problem. A run pinned to too few host CPUs gives a different result each time; the same run
unpinned, or pinned to enough CPUs, gives the same result every time.

Where. Not located. The pinned runs differ in thread.nonidle_elapsed_time and in statistics
that follow from it (ddr.*, rob_timer.*, L1/L2 access-mru).

Evidence. ag_u_git_status on tsv_16384k_ea9b4d7e_h_tree_bottom, this commit, thread
.nonidle_elapsed_time in fs:

    unpinned, num_host_cores unset or 4, 4 runs    269,639,014,636 every time; all statistics
                                                    but wall-clock equal the el8 build's run
                                                    of 2026-12-09
    taskset 96-111, num_host_cores 16, 2 runs       269,639,014,636 both
    taskset 96-99, num_host_cores 4, 2 runs         269,441,368,012 and 269,442,740,558
    el8 build, taskset 104-107, 1 run               269,439,015,076

codex_sandbox on 8 cores, ddr5x8, 40M instructions summed (the load sweep's setup, shortened),
barrier.global_time in fs:

    unpinned, 2 runs                                871,261,760,390 and 869,561,760,390
    taskset to 4 CPUs (96-99, 100-103), 2 runs      870,761,760,390 and 873,361,760,390

The two unpinned 8-core runs differ in 807 statistics. A multi-core run is not repeatable even
with enough CPUs: its threads run at once inside a barrier quantum, and the order they update
shared caches, DRAM and the mesh follows host scheduling. Over these 4 runs the range is 0.44%.

Failing case. One run of a multi-core job cannot resolve a difference smaller than this range.
A single-core job pinned to 4 CPUs varies (0.074%); pinned to 16 or unpinned it repeats exactly.

Effect on the readings. The load sweep's speedups differ between designs and agent counts by 1%
to 60% (AGENTS.md), well above 0.44%; a difference under about 0.5% between two load-sweep
cells is not a result from one run each. The single-agent iso-area runs were unpinned but ran
40 at a time on a loaded host: ag_u_git_status on the DDR5 baseline (2026-12-08) reads
317,540,281,802 fs non-idle time; rerun alone, unpinned or on CPUs 96-111, 317,345,184,192 fs
(0.06% less, study/refset). A single-core job also varies when the host is crowded.

Fix. Not a code change: a rule. A single-core job runs on 16 CPUs to itself, and is compared
exactly. A multi-core result is compared against a spread measured from repeated runs
of that job (docs/running REFERENCE SET). Whether the spread shrinks with run length is open: the load sweep
ran 10 times longer than these runs.
