# No reference set to check a change against

Problem. A change to the simulator or the tools has nothing short to rerun and compare with, so
its effect on results is unknown until a sweep finishes hours later.

Where. docs/running REFERENCE SET (planned, not built); docs/plan S1b.

Evidence. Shortest finished jobs today: ag_u_git_status 35 s (tsv_16384k_ea9b4d7e_h_tree_bottom)
and 116 s (DDR5 baseline); codex_sandbox on 8 cores at 400M instructions 521-1304 s
(study/loadsweep-100mm2, job.json seconds).

Failing case. P0.1 changes the host-core count: without a reference set nothing shows that
results stay the same.

Effect on the readings. None directly; it is how every later change is checked.

DESIGN

    study/refset/        a sweep root run by tools/memory3d_sweep.py
      run.sh             three parts, each with the CPU setup of the sweep it stands for, run
                         one job at a time on CPUs 96-111 (--parallel 1, num_host_cores 16), so
                         single-core jobs repeat exactly (reports/007):
                           traces: iso-area single-core setup (isoarea-100mm2/run.sh part 1)
                                   ag_u_git_status, whole ROI from cold caches
                                   (roi-icount:10000:0:2245943)
                           loads8: load sweep setup (loadsweep-100mm2/run.sh), codex_sandbox on
                                   8 cores, warmup 41M and measured 41M instructions summed over
                                   cores (one pass of the 5,146,711-instruction trace a core each)
                           loads64: the same on 64 cores (size 8:8 mesh), the mesh under load;
                                   length set by one timing run to stay under 5 min
                         each on the DDR5 baseline of its sweep (baseline; ddr5x8) and
                         tsv_16384k_ea9b4d7e_h_tree_bottom: 6 jobs.
                         The root links the memory3d design folders of isoarea-100mm2, which
                         find_designs needs.
      refcheck.py        reads every job's sim.stats with sniper_lib (roi-begin to roi-end
                         deltas, the same reads collect makes), baselines included. For each
                         job: refuses a run whose sim.out lacks the ROI end or whose log has an
                         abort (reports/003); then compares every statistic with saved/ and
                         marks a change: any change for a single-core job, a change larger than
                         that statistic's spread for a multi-core job. Exit 1 on a mark.
                         `refcheck.py --save` writes saved/; `--spread` runs on several copies.
      saved/             one JSON a job: every ROI-delta statistic of the saved run (in git)
      spread/            one JSON a multi-core job: for each statistic, the range over 10 runs
                         on one commit, widened by half again (in git)

    Use: `study/refset/run.sh run && study/refset/refcheck.py`. A change meant to move results
    moves them the way its design said; saved/ and spread/ are then re-made on the new commit in
    the same commit. The spread holds only for the same pin set and --parallel it was made with.

    Not covered: refresh (the runs end before 32 ms; reports/002); per-controller and per-slice
    statistics are compared only as far as sim.stats records them.

Expected cost: about 15 min a set, one job at a time; the 4 multi-core jobs 10 times (about
2 h, in the background) to make the spread. docs/running REFERENCE
SET is updated in the same commit.
