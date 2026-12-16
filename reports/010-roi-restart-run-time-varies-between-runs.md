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

Test without restarts (2026-12-15, commit 3cfb422). 10 runs a design of 8 copies under
last-restart, 16M + 16M, no app start inside the window (8 before the ROI ends). Windows
15.95M to 16.02M, every core 0.95 to 0.99 of the median. global.time: ddr5x8 1.99% sd (range
7.1%); stacked 12.42% sd (range 36.3%), in two groups: 8 runs near 3.67e11 fs and 2 near
2.7e11 fs. So restarts are not the main cause.

Cause of the two groups: the barrier lags the cores at roi-begin. global.time is the barrier's
global_time from roi-begin to roi-end. During warmup the barrier advances in steps of
perf_model/fast_forward/oneipc/interval = 100000 ns (config/base.cfg:192), 1e11 fs. At roi-begin
the cores' own clocks (performance_model.elapsed_time, raw in sim.stats.sqlite3) run up to one
step ahead of it: stacked-01 barrier 2.443e12, cores 2.543e12 fs; stacked-03 barrier 2.545e12,
cores 2.547 to 2.557e12. At roi-end they agree. global.time counts the lag as window time, and
the "idle" above is that lag: the idle counter between start and roi-begin is its negative.
sniper_lib's per-core elapsed_time is taken from the barrier's begin too, so it carries the lag.

Measured from the raw per-core clocks instead (sd over 10 runs):

    runs                        global.time   mean core clock   max end - max begin
    last-restart 16M ddr5x8       1.99%          1.59%             1.70%
    last-restart 16M stacked     12.42%          3.78%             4.08%
    roi-restart 82M ddr5x8        7.02%          3.73%             2.43%
    roi-restart 82M stacked       9.91%          6.63%             6.66%

The lag is most of the noise without restarts. With restarts 2.4% to 6.7% remains, a second
source not yet found.

Effect on the readings, measured. Every mix speedup divides by global.time
(tools/memory3d_sweep.py:542, 608). The lag of the fastest core at roi-begin, against global.time:

    run                                       global.time   lag        share
    64-core reference, stacked (current,s01-03)  4.05-4.12e11  0.90-0.94e11  22-23%
    64-core reference, ddr5x8 (current,s01-03)   4.81-4.86e11  0.77-0.82e11  16-17%
    check 3 (64 cores, roi-restart), ddr5x8      1.32e13       4.99e12       38%
    check 3 (64 cores, roi-restart), stacked     8.18e12       1.51e12       18%

At 64 cores some core is nearly always a full step ahead, so the lag is steady (hence the
reference job's 0.6-1.05% sd) but large, and it differs by design. On the 64-core reference job
global.time gives the stacked design 1.18x over ddr5x8 (4.84/4.11); the cores' clocks give
1.27x ((4.84-0.79)/(4.11-0.91)). Every multi-core reading in AGENTS.md is measured this way.
The check 3 lags exceed one warmup step and are not explained yet.

Test (a), 2026-12-15, commit 24c4caa: the same 8-copy last-restart runs (10 a design) and the
64-core reference job (2 a design, 32M + 32M), with -c perf_model/fast_forward/oneipc/interval=100
(100 ns). Lag here is the mean core clock at roi-begin less the barrier's; sd over the runs:

    runs                        global.time   mean core clock   lag share   mean global.time
    8 copies 16M ddr5x8 (10)      0.85%          0.85%            0.4-0.7%    3.68e11
    8 copies 16M stacked (9)      5.79%          5.85%            0.1-0.4%    2.73e11
    64-core ref ddr5x8 (2)        0.20%          0.17%            0.5-0.6%    4.04e11
    64-core ref stacked (2)       0.04%          0.17%            0.2-0.4%    3.15e11

The lag falls from 17-28% of global.time to under 1%, and global.time then agrees with the
cores' clocks. The cores' clocks do not move with the interval: at 100 us the same 8-copy runs'
mean core clock is 3.62-3.79e11 (ddr5x8) and 2.66-2.97e11 (stacked). The 64-core reference job's
global.time drops from 4.84e11 to 4.04e11 (ddr5x8) and from 4.11e11 to 3.15e11 (stacked): the
stacked design's gain over ddr5x8 is 1.28x, not 1.18x. Confirmed: the barrier lag is the cause.

What remains is real run-to-run variation on the stacked design, on both clocks: 8 of 9 runs at
2.66-2.74e11 fs and one (n08-stacked-02) at 3.15e11, 18% slower, with no lag. The 100 us test
had the same shape on core clocks: 8 at 2.66-2.69e11, stacked-07 2.82e11 and stacked-08 2.97e11.
This is the second source, and it is present without restarts. Not yet found.

At 100 ns, 10 of the 20 8-copy runs died of SIGSEGV after the ROI ended (0 of 20 at 100 us; the
4 64-core runs exited 0). Backtrace: HooksManager::callHooks (hooks_manager.cc:49) from
BarrierSyncServer::barrierRelease (barrier_sync_server.cc:290), during fast-forward, as a new
application is created. This is reports/008's crash, made frequent. 9 of the 10 wrote sim.stats
and are read above; n08-stacked-04 wrote none and is not read. Runs:
/tmp/claude-449447/s/749147058221/scratchpad/p011b (scratch).

Next. Find why one stacked run in 5 to 10 runs 5-18% slower on its own clock.

Fix. Not designed. Candidates for the owner: set the barrier to the cores' time at roi-begin
(Sniper code); a smaller fast-forward interval (config: test (a) shows it removes the lag; the
8-copy runs took 108-113 s of wall time against 86-95 s, the 64-core run left its ROI at 181 s
against 208 s; it crashes half the 8-copy runs after the ROI until reports/008 is fixed); or measure windows from the per-core clocks (sweep and refcheck only,
also re-reads old runs).

DESIGN (owner approved building it 2026-12-15; revised after second-model review)

Cause, in the code. MagicServer::enablePerformance (common/system/magic_server.cc) recorded the
"roi-begin" stats first, then called Simulator::enablePerformanceModels, which calls
FastForwardPerformanceManager::disable. In fast-forward, barrierRelease sets m_global_time to
the release time (barrier_sync_server.cc:286) and the cores then run on to m_global_time plus
perf_model/fast_forward/oneipc/interval before they sync again. disable() raises
m_next_barrier_time to the latest running core clock but leaves m_global_time; the first
detailed release sets m_global_time = m_next_barrier_time (:286). The snapshot held the stale
value, and global.time counted the gap.

Change (the reviewer's option b):
1. BarrierSyncServer::setGlobalTime(t): m_global_time = max(m_global_time, t), declared in
   ClockSkewMinimizationServer.
2. disable(), after setFastForward(false, ...): setGlobalTime(getGlobalTime(true)), so the clock
   holds m_next_barrier_time, the value the first detailed release gives it.
3. enablePerformance leaves fast-forward (enablePerformanceModels, setInstrumentationMode) before
   recordStats("roi-begin").

The first version set the clock from the core clocks before the snapshot and left the order. The
review found that other cores keep running unlocked in fast-forward between that read and
disable(), up to one per-core periodic hook (10,000 instructions, about 2e9 fs), so a varying gap
of up to about 2e9 fs would remain. With the order changed everything happens under the
thread-manager lock the hook holds, and the snapshot's clock equals the first release exactly.

What else moves. Cores behind the leader run in detailed mode during the snapshot; their work
falls before the ROI. HOOK_INSTRUMENT_MODE fires before the snapshot (no script in the study
listens to it). The roi-begin snapshot's thread.* statistics change (thread_stats_manager
pre_stat_write reads the global clock), and sniper_lib derives per-core elapsed_time,
idle_elapsed_time and cycle_count from global.time, so those move with it. Other readers of the
global clock: scheduler_pinned_base (only on a setaffinity in that span), smt_timer (rob_smt
only), queue_model_windowed_mg1 (not used in the study), stats event times and markers. Out of
scope: the sampling manager's own fast-forward exit and runs with no fast-forward model.

Expected effect on the reference readings (from re-reading existing runs, barrier end less the
latest core clock at roi-begin):
- Single-core reference job (ag_u_git_status, baseline): global.time drops by 1.96e9 fs of
  3.19e11, -0.61%; the barrier never fired in its 10,000-instruction warmup, so its begin was 0.
  Per-core elapsed, idle and cycle statistics and thread.* move with it; every count stays
  exact. Its saved run is rewritten.
- 64-core reference job: global.time drops about 0.8e11 fs (ddr5x8, to about 4.04e11) and 0.9e11
  fs (stacked, to about 3.19e11); stacked over ddr5x8 from 1.18x to about 1.27x (the 100 ns test
  measured 4.04e11, 3.15e11, 1.28x). Counts within spread. Its spread is rebuilt.
- Single-agent sweep (AGENTS.md "fast 1.13-1.18x, slow 0.76-0.80x"): the gap is 0-3.1% of a
  trace's window. Per-design geometric means move -0.14% to +0.18%, single traces -1.6% to +1.0%;
  the reading stays 1.13-1.18x and 0.76-0.80x. (Whether the warmup gap is the same in fs for
  every design is not established: warmup adds modeled memory latency to the fast-forward clock.)
- Mixes: mix8_long's gap is up to 21% of its window; the load sweep's 0.1-0.3%.
- The 8-core roi-restart job's remaining 2.4-6.7% sd: not touched.

Check: the reference set (single-core jobs change only in time-derived statistics, as above),
then the 8-copy last-restart test at the default interval: global.time sd should fall to the
core-clock figures (ddr5x8 about 1.6%, stacked about 3.8%).

Reference set on commit 5cb24ce (study/refset/runs/p011), against saved/ and spread/ of the old code:
- baseline ag_u_git_status: global.time 3.1926e11 -> 3.1730e11 fs, -0.6143%, exactly the 1.961e9 fs
  predicted. 11 of 2489 statistics moved, all derived from time: barrier.global_time(_begin),
  global.time(_begin), performance_model.elapsed_time, cycle_count, idle_elapsed_time, ipc,
  thread.bottle_contrib_time, thread.bottle_runtime_time. No count moved.
- tsv_16384k_ea9b4d7e_h_tree_bottom ag_u_git_status: -0.7222% (the same 1.961e9 fs of a shorter
  window), the same 11 kinds of statistics.
- idle_elapsed_time is now slightly negative on both (-0.9e8 and -1.2e8 fs): at roi-end the core's
  clock is about one 100 ns quantum ahead of the barrier's. It was hidden inside the old gap.
- 64-core job: global.time ddr5x8 4.027e11 fs (-17.1%), stacked 3.135e11 fs (-23.5%); stacked over
  ddr5x8 1.285x (100 ns test: 4.04e11, 3.15e11, 1.28x). The other 13 headline statistics lie
  within 2.2 sd of the old spread.

8-copy last-restart test on commit 5cb24ce (16M + 16M, default 100 us interval, 10 runs a design;
/tmp/claude-449447/s/749147058221/scratchpad/p011c, scratch). All 20 exited 0. global.time now
equals the latest core's end less the latest core's begin to 0.1% in every run.

    runs            global.time sd   before the fix   mean core clock sd   mean global.time
    ddr5x8 (10)        1.28%            1.99%              0.96%             3.58e11
    stacked (10)       4.43%           12.42%              4.23%             2.70e11

What remains on the stacked design is the real variation found in test (a): 8 runs at 2.61-2.67e11
fs, n08-stacked-01 at 2.83e11 (+6%) and n08-stacked-03 at 3.00e11 (+13%).

64-core spread on commit 5cb24ce (p011 and f01-f09, run one after another 12:01-14:40, CPUs
96-111): all 18 runs ok. global.time, fs:

    run       p011    f01     f02     f03     f04     f05     f06     f07     f08     f09
    ddr5x8   4.027   4.046   4.021   4.017   4.022   4.042   4.026   4.018   4.038   4.016  (e11)
    stacked  3.135   3.143   3.147   3.164   3.204   3.207   3.215   3.197   3.198   3.197  (e11)

ddr5x8 sd 0.27% (old spread 1.05%); stacked sd 0.95% (old 0.61%). With the check's 5.01 sd limit
the reference set now misses a change under about 1.4% (ddr5x8) or 4.7% (stacked) in 64-core
global.time. The stacked runs fall in two groups, the first four at 3.135-3.164e11 and the last
six at 3.197-3.215e11. f01 and f03 took 1783 s and 1664 s of wall time against 250-370 s for the
rest, so the host was busy for part of the first group; whether host load moves the simulated
result (thread interleaving in a multi-threaded run) is not established. It is part of the
remaining stacked variation (P0.11).

Host-load test on commit 5cb24ce (study/refset/runs/h1i..h3l, driver in scratch p011d): the
64-core job run six times, alternating idle and loaded, both designs each time. Loaded: 16 busy
loops, one pinned to each of CPUs 96-111 (inside the core budget); Sniper's wall time rose from
about 250 s to about 2,300 s. All 12 runs ok. global.time, e11 fs:

    run       h1i     h1l     h2i     h2l     h3i     h3l     idle mean  loaded mean
    ddr5x8   4.000   4.034   4.020   4.058   4.024   4.040     4.015      4.044  (+0.7%)
    stacked  3.188   3.154   3.156   3.055   3.190   3.107     3.178      3.105  (-2.3%)

Host load moves the simulated result. The stacked design gets faster under load, as the busy
first group of the spread did; ddr5x8 gets slightly slower. Under load both designs also run
0.2-0.6% more instructions in the window. The loaded stacked mean sits 3.8 standard errors below
the 10-run spread's mean (3.181e11); h2l alone is 4.2 sd below, inside the check's 5.01 sd limit.
With 3 runs a side this measures the direction and rough size, not a precise figure. A likely
path, not shown: inside one barrier quantum (100 ns) the threads run unsynchronized, so the order
in which cores reach a shared queue (mesh link, DRAM controller) follows host scheduling. The
stacked design spends most of its memory time queueing in the mesh, ddr5x8 in DRAM.

The 8-copy test's two slow stacked runs do not follow the same pattern. n08-stacked-01 (+6%) and
-03 (+13%) took 122 s and 97 s of wall time, but -10 took 120 s at a normal result (2.64e11);
the other seven took 83-89 s.

What this means for the study: two runs of one job can differ by about 2% in stacked 64-core
global.time from host load alone, and the reference spread mixes quiet and busy runs. Open
question for the owner: run only on a quiet host and flag runs whose wall time is out of line,
or test a smaller barrier quantum (clock_skew_minimization/barrier/quantum, base.cfg:57) to see
whether it shrinks both this and the run-to-run variation.
