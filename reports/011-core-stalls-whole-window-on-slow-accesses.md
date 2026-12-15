# A core can stall for a whole 64-core window on cache hits that take 0.24 ms each

Problem. In P0.10 check 3 (codex_sandbox on 64 cores, tsv_16384k_ea9b4d7e_h_tree_bottom,
330M + 660M, --sim-end=roi-restart, commit 8b83a76), core 0 ran 7,709 instructions of the
660M window; the median core ran 10.2M. Its 3,938 memory accesses averaged 2.4e11 fs
(0.24 ms) against about 1e8 fs (100 ns) on core 1, and nearly all were translation and data
cache hits. The run otherwise passed: window 659.85M, exit 0, sim.out written, no fault.

Where. Not yet known. Core 0's time goes to the data cache (rob_timer.cpiDataCacheunknown
8.31e12 fs against a global.time of 8.19e12 fs) and to stores (store queue full 4.2e7
times). Its L2.uncore-time-dram-queue is 1.5e14 fs against 1.4e13 on core 1. Candidates: a
queue or contention model charging a request against a far-off time when one core's clock
lags the others, or MimicOS work booked to core 0 (reserve_thp allocated 1,879 4 KB pages, all
on core 0).

Evidence. Run folder: the scratchpad p010/c3-stacked of session 01Pm8Lvi2RvtPv7S8jj7oMXX (not
kept); roi-begin to roi-end, read with sniper_lib:

    statistic                                   core 0      core 1
    performance_model.instruction_count         7,709       10,030,740
    memory_manager.memory_accesses              3,938       3,017,000
    memory_manager.memory_access_latency (fs)   9.60e14     3.13e14
    rob_timer.cpiDataCacheunknown (fs)          8.31e12     3.06e9
    rob_timer.store_queue.no-free-slots         4.24e7      1.75e4
    L2.uncore-time-dram-queue (fs)              1.53e14     1.40e13
    performance_model.idle_elapsed_time         -1.5% of global.time (not idle)

App 0 was created once and never restarted (every other app 3 or 4 times), and the log has no
line about it after "Thread 0 (app 0) started on host CPU 97". The ddr5x8 run of the same check
had no such core (min core 0.91 of the median).

Failing case. 1 of 2 64-core roi-restart runs: one copy makes almost no progress for the whole
window while its core counts as busy.

Effect on the readings. A core that runs nothing lowers the mix's geometric-mean speedup
without bound, so a reading with such a core is wrong. The old load sweep has none: in all 31
readable jobs under study/loadsweep-100mm2 (8 to 64 agents, 5 designs and DDR5) the slowest
core runs 0.85 to 1.00 of the median (baseline/codex_n64 unreadable: no roi-end). So a core
stalled for a whole window does not explain the old 3200M windows (reports/009, open
question). Shorter bursts of the same fault may be part of the run-to-run variation in
reports/010.

Fix. Not designed. First: find the access that takes 0.24 ms (log the request time against the
core's time in the queue model), and check the old load-sweep jobs for a core below half the
median.
