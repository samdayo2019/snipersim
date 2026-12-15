# Under roi-restart, the 8-core job's ROI time varies 7-10% between identical runs

Problem. Ten identical runs of the 8-core reference job (codex_sandbox x 8, 41M + 82M,
--sim-end=roi-restart, commit 8b83a76) give the same work but not the same time. global.time
has a 9.9% sd (stacked) and 7.0% sd (ddr5x8), with ranges of 29% and 24%. The 64-core job
(last-restart, 32M + 32M, no restart inside its window) varies 0.61% and 1.05% sd.

Where. Not yet known. The two candidates are restarts inside the window
(TraceManager::signalDone -> newThread, common/trace_frontend/trace_manager.cc) and
multi-core timing in general. The old 8-core job measured an empty window (reports/009), so
no earlier figure exists for 8 cores.

Evidence. Runs study/refset/runs/n08-01 .. n08-10, all status ok with no fault in the log.
Each window is 81.96M to 81.99M, and every core runs 0.94 to 0.99 of the median core's
instructions. Summed over cores, each headline statistic's sd over the 10 runs:

    statistic                       stacked   ddr5x8
    global.time                      9.91%     7.02%
    instruction_count                0.01%     0.01%
    L1-D, NUCA, dram reads/writes    0.4-0.6%  0.3-0.4%
    L2.load-misses-data              3.92%     1.22%
    dram.total-access-latency        3.13%     4.32%
    mesh total/contention delay      1.2-1.4%  1.3-1.6%

The memory traffic repeats; the time does not. Runs fall into two groups by
performance_model.idle_elapsed_time, the mean over cores as a share of global.time. One
group sits near -3% (an artifact of the roi-begin snapshot; read as no idle), the other
at 7-11%:

    stacked  no idle: n08-02 03 04 07 08 10   global.time 1.25 to 1.52e12 fs
             idle:    n08-01 05 06 09         global.time 1.47 to 1.66e12 fs
    ddr5x8   no idle: n08-05 (and 04 at 3%)   1.59 to 1.66e12 fs
             idle:    the other 8             1.85 to 2.03e12 fs

Idle time is not the whole of it. Busy time (global.time less idle) still ranges 1.30 to
1.57e12 fs on the stacked design, 20%. In the slowest stacked run (n08-01) every core is idle
6-12% of the window, and a restarted thread on core 7 shows thread.elapsed_time 1.95e11 fs
against nonidle 3.7e9 fs.

Failing case. One 8-core roi-restart job, run twice, gives global.time values up to 29%
apart. At 8 agents the fast designs' speedups over DDR5 are 1.37-1.38x (AGENTS.md), so one
run per design cannot separate designs, nor rank them reliably against DDR5.

Effect on the readings. The 8-agent and larger load-sweep readings are already in question
(reports/009). Rerunning them with roi-restart would put this noise into every speedup if
restarts cause it. For the reference set, a spread built from these 10 runs would let the
8-core job's check see only global.time changes over about 50% (t(9) x sd x sqrt(1 + 1/10)).
saved/ and spread/ for codex_n08_ref are not written until the owner decides.

Next. A test that tells the two candidates apart: 10 runs of 8 copies under last-restart with
a window inside one pass (16M + 16M, no copy restarts before the ROI ends). If their time
repeats near the 64-core figure, restarts cause the noise; if not, 8-core timing does. About
1 hour on CPUs 96-111 once check 3 is done.

Fix. Not designed.
