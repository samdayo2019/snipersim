# The DRAM latency statistic disagrees with the speedup in mix8_long

Problem. The average DRAM latency read for mix8_long does not agree with its speedups; the
statistic is suspected to count accesses from before the ROI.

Where. To find: the dram latency counters (common/performance_model/dram_perf_model_detailed.cc)
and how peek.py reads them (study/isoarea-100mm2/peek.py).

Evidence. To gather: the latency and speedup rows of mix8_long from dash/cells.csv, and the same
statistic read at the ROI begin and end markers of sim.stats.

Failing case. mix8_long against the other three mixes.

Effect on the readings. The latency column of the mixes, not their speedups.

Fix. Read every latency as the difference between the ROI end and ROI begin snapshots in
sim.stats, in peek.py and in the bridge.
