# A 64-core run can crash after its ROI in the periodic-instruction hook

Problem. One reference-set run of codex_sandbox on 64 cores with ddr5x8 (spread run s05) left
its ROI normally, then died of SIGSEGV with a null access. The sweep marked it ok (returncode
139, reports/003). It wrote sim.stats.sqlite3 but no sim.out.

Where. Backtrace: hashtable lookup inside Core::hookPeriodicInsCall
(common/core/core.cc:194), from Core::countInstructions, from TraceThread::m_run_func_default
(common/trace_frontend/trace_thread.cc:1644). The log shows "Leaving ROI after 206.61
seconds", the switch back to FAST_FORWARD, "Creating new application with app id = 53",
then the fault, 70 seconds later. Run folder: study/refset/runs/s05/ddr5x8/codex_n64_ref.

Evidence. 1 crash in the 14 finished 64-core reference-set runs so far (7 with ddr5x8, 7
with the stacked design), none in the 8-core or 1-core runs. No sniper.log under study/
isoarea-100mm2 or study/loadsweep-100mm2 shows a SIGSEGV.

Failing case. A multi-core mix with --stop-after-roi whose threads keep running, or start a
new application, after the ROI ends. Whether the hooks table is being torn down or extended
while a trace thread calls into it is not yet known.

Effect on the readings. None known: the ROI statistics are written before the fault, and
refcheck.py refuses the run because its log carries the fault. Any sweep that reads only
job.json's status would count it as finished.

Lead (second-model review of reports/009, not yet confirmed). HooksManager::callHooks reads
m_registry[type] (hooks_manager.cc:47), an unordered_map (hooks_manager.h:104), with
operator[], which inserts a missing key and can rehash. HOOK_PERIODIC_INS is called under the
thread lock (core.cc:197); HOOK_APPLICATION_EXIT and HOOK_APPLICATION_START under m_lock only
(trace_manager.cc:140, 305). The first exit or start of a type with no registered hook can
rehash under a concurrent lookup: a null access in a hashtable lookup, as seen. The first
app exit of a 64-copy run with --sim-end=last-restart comes near the ROI's end.

Second site (2026-12-15, reports/010 test (a)). With perf_model/fast_forward/oneipc/interval
at 100 ns instead of 100 us, 10 of 20 8-copy last-restart runs died of SIGSEGV after the ROI
(0 of 20 at 100 us). Backtrace: HooksManager::callHooks (hooks_manager.cc:49) from
BarrierSyncServer::barrierRelease (barrier_sync_server.cc:290), from
FastForwardPerformanceManager::hook_instr_count, in fast-forward, as "Creating new application"
is logged. A shorter interval calls the hook from barrierRelease 1000 times as often, which
fits the lead above: a lookup racing an insert of the first HOOK_APPLICATION_START.

Fix. Not designed. First, how often: count it over the remaining spread runs. Then read what
the hook at core.cc:194 looks up after the ROI ends.
