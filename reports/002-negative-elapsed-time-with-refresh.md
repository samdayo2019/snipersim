# Negative elapsed time with DRAM refresh on

Problem. With refresh on, an 8-core run aborts on a time that goes backwards.

Where. common/performance_model/shmem_perf_model.cc:57

    LOG_ASSERT_ERROR(t_elapsed_time >= i_elapsed_time,
          "t_elapsed_time(%s) < i_elapsed_time(%s)", ...)

Evidence. The DDR5 baseline of mix8_long (isoarea-100mm2, before baseline-mixes-old-l3-8MB/
was set aside) aborted with SIGABRT on this assert. It aborted only in runs past 32 ms of
simulated time, the refresh interval of dram_configs/ddr5_4800.

Failing case. mix8_long, DDR5 baseline, refresh_interval 32 ms: abort. The same run with
refresh_interval=0 finishes.

Effect on the readings. Every run today has refresh off, so no reading includes refresh. A fix
lets refresh be modeled for DDR5 and for the stacked designs (docs/plan P1.4).

Fix. Not known. Find which component returns a completion time earlier than its request when a
refresh is pending (dram_perf_model_detailed.cc, refresh path), using a minimal run that crosses
32 ms.

Related waiver. common/performance_model/queue_model_history_list.cc gives a packet whose time
lies past the free interval list no queue delay and counts it in num-requests-bad-time (commit
5d48512), instead of aborting. A run with a nonzero count carries a corrupt packet time.
