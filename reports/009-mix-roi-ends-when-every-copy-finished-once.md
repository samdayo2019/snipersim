# A mix's ROI ends when every copy has run once, not at its instruction count

Problem. With run-sniper --sim-end=last-restart, Sniper stops as soon as every app has finished
at least once; restarts only keep the early finishers busy until then. The roi-icount target in
the workload line is reached only if the run lasts that long. In most load-sweep and reference
runs it does not, so the measured window is shorter than asked for and differs between runs.

Where. common/trace_frontend/trace_manager.cc:315-319 (stop once m_num_apps_nonfinish reaches
0); run-sniper:501-503 (last-restart sets restart_apps=true, stop_with_first_app=false).
codex_sandbox is 5,146,711 instructions, so N copies stop after about N x 5.15M in all.

Evidence. Load sweep (study/loadsweep-100mm2, warmup 0), the "Simulated" line of sniper.log:
    codex_n08  asked 400M    ddr5x8 41.4M, ea9b4d7e 41.7M
    codex_n16  asked 800M    ddr5x8 83.9M, ea9b4d7e 92.2M
    codex_n32  asked 1600M   ea9b4d7e 216.9M
    codex_n64  asked 3200M   ddr5x8 337.5M (127 app starts), df6f3a13 375.0M (127),
                             ea9b4d7e 3200.3M (959), hb_vbl p128 3200.3M (851)
Two of the 64-copy runs went on to the full count, but no copy was slow: every core ran 43.6M
to 60.6M instructions in the window (8 to 12 passes). The stop on "every app finished once"
did not fire. Leads, not yet checked: createApplication (trace_manager.cc:237-239) raises
m_num_apps_nonfinish for apps created at run time, and app 0 is MimicOS. Reference set (study/refset), codex_n08_ref, warmup 41M +
measured 41M: the run stops at about 41M, so every measured window is 0.5M to 0.9M
instructions at IPC 0.01, and global.time ranges from 6.0e9 to 5.1e11 fs over 7 runs. The
64-copy reference job (32M + 32M against about 329M) is not affected: 31.9M measured.

Failing case. Any mix whose warmup + measured exceeds about one pass of every copy.

Effect on the readings. Speedup is a geometric mean of per-core instruction rates, so windows
of different lengths can be compared, but here they are not like for like: with warmup 0, a
one-pass window starts from cold caches throughout, while a 3200M window is mostly steady
state. The 64-agent readings in AGENTS.md compare ea9b4d7e and hb_vbl over 3200M against
ddr5x8 over 337.5M; df6f3a13 against ddr5x8 is one pass each. The 8, 16 and 32-agent readings
are one pass each, from cold caches, and so are like for like with each other but not the
400M to 1600M windows the plan names. The reference set's 8-copy job measures nothing useful.

Fix. The owner chose (2026-12-14) to end a mix by its instruction count, restarting copies
for as long as the window lasts, over sizing windows below one pass.

DESIGN

Change, one commit, off unless asked for:
  1. config/base.cfg [traceinput]: restart_until_roi_end = false.
  2. common/trace_frontend/trace_manager.{h,cc}: read the key. When true, require
     restart_apps = true and stop_with_first_app = false (LOG_ASSERT_ERROR otherwise).
     Also require general/roi_script = true: with ROI_FULL the ROI ends only in ~Simulator
     (simulator.cc:233-235) and the run would restart copies forever. Register a HOOK_ROI_END
     callback that sets m_roi_ended, a std::atomic<bool>, taking no lock: the hook fires from
     roi-icount under the thread lock (core.cc:190-201, magic_server.cc:356), while signalDone
     holds m_lock and its restart takes the thread lock (thread_manager.cc:68-70), so taking
     m_lock in the hook could deadlock. In signalDone, when an app finishes: if m_roi_ended,
     stop(); else restart it. A stale read costs one more restart. The "every app finished
     once" stop is skipped. stop() is already called from signalDone today
     (trace_manager.cc:311-319). The window then ends where roi-icount ends it, and the run ends at the
     next app finish after that, within one pass of fast-forward. With --stop-after-roi the
     sweep stops it sooner, as today.
  3. run-sniper: a new --sim-end value, roi-restart, that sets the three keys.
  4. tools/memory3d_sweep.py: accept roi-restart in a mix line's end column.

Unchanged: first, last and last-restart behave as before; the speedup formula (geometric
mean of per-core instruction rates).

Not a cold start per pass: MimicOS reuses a restarted copy's context (mimicos.cc:162-169), so
page tables and memory areas carry over from the last pass. A copy that ends aborted is not
restarted and its core idles; check 2's per-core spread catches it.

Window sizes, data and not code, set in each loads.tsv: warmup one pass of every copy
(N x 5.15M), measured two passes (2 x N x 5.15M); the owner may choose others.

Checks:
  1. Off: the reference set passes (single-core jobs exact, 64-core jobs within spread).
  2. On, codex_sandbox on 8 cores, 41M + 82M, 5 runs, each under a timeout (a hang fails):
     the window, summed from sim.stats between roi-begin and roi-end, is 82M within one
     periodic-hook interval (waived to 0.1%, see Results); no core's count in the window is below half the median; the run
     ends by itself after the ROI, without --stop-after-roi, within one pass (app starts after
     the ROI end at most one per copy); exit 0, sim.out written, refcheck finds no fault.
  3. On, 64 cores, 330M + 660M: as check 2, 2 runs.
  4. On, without --roi-script: a clean assert at startup.
  5. The reference set's 8-core job becomes 41M + 82M with roi-restart; its spread is rerun.

Results (binary of the P0.10 commit's code, built before commit):
  1. Pass: run p010off, 0 of 3629 and 0 of 2489 single-core statistics moved, 0 of 14 headline
     statistics on either 64-core job.
  2. Pass under a waiver. Five runs (ddr5x8 x3, ea9b4d7e x2) exit 0 in 6 to 8 minutes, sim.out
     written, no fault, no app start after the ROI end, every core 0.95 to 0.99 of the median.
     The windows are 81.95M to 81.99M, 5k to 46k (0.01% to 0.06%) short of 82M, beyond the
     one-interval bound above. The shortfall is not from this change: under last-restart the
     64-core reference job asked 32M and sim.stats shows 31.8M (0.6% short); roi-icount counts
     the global instruction count, which runs ahead of performance_model.instruction_count.
     WAIVER (owner, 2026-12-14): check 2's window bound is 0.1% of the asked count, not one hook
     interval. It still fails the old mode, whose window was one pass (41M, 50% short).
  4. Pass: "*ERROR* traceinput/restart_until_roi_end needs general/roi_script=true
     (--roi-script)", exit 134.
  3. Fail. ddr5x8: window 659.75M (-0.04%), min core 0.91 of the median, no app start after the
     ROI, exit 0 in 5039 s, sim.out written, no fault. Stacked: window 659.85M (-0.02%), exit 0
     in 5376 s, but core 0 ran 7,709 instructions (median 10.2M): reports/011. Mean idle 7.4%
     and 7.6% of the window, one core up to 38% (reports/010).
  5. Runs done (study/refset/runs/n08-01..10, all ok, windows within 0.1%); saved/ and spread/
     held: global.time varies 7-10% sd (reports/010).
Run logs: the scratchpad p010/ of session 01Pm8Lvi2RvtPv7S8jj7oMXX (not kept).

Cost. A 64-core job at one pass + two passes is about 990M instructions in all: 4 to 6 hours
on the old runs' speed (ddr5x8 337M in 6900 s; ea9b4d7e 3200M in 42,580 s).
