# The sweep marks an aborted trace or mix run ok

Problem. For a trace or mix workload, tools/memory3d_sweep.py files the stats of a run that
crashed, as it does for a trace whose tail is corrupt, and marks the job ok. An assertion abort
then looks like a finished run.

Where. tools/memory3d_sweep.py:436-454 (stats filed after a crash; status ok when sim.stats
exists).

Evidence. mix8_long's DDR5 baseline aborted on reports/002 and its job.json said ok.

Failing case. Any trace or mix run that aborts before its ROI ends: job.json ok, speedups
computed from a partial run.

Effect on the readings. None known today; the one case found was rerun. Without the fix a new
abort enters the results silently.

Fix. Mark a run ok only when its log carries no Sniper error or abort and its instruction count
reached the workload's ROI end; otherwise a new status, aborted.
