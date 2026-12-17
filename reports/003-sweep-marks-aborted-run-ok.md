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

Second case (2026-12-16). A 64-core run under --stop-after-roi left the ROI, the sweep stopped
Sniper 10 s later, and job.json says ok with sim.stats.sqlite3 but no sim.out (reports/011). Its
statistics are complete (roi-end in the database, the "[SNIPER] Simulated" line logged).
run-sniper writes sim.out after any Sniper exit, aborts included (an empty one when roi-end is
missing); sim.out is missing only when the sweep kills run-sniper too. 7 of the 160 reference-set
jobs under study/refset/runs have no sim.out the same way (h1l, h2l, h3l, s05, f03, all on a
loaded host), and refcheck.py read them, so sim.out is not what a result rests on today.

DESIGN (2026-12-16, revised after second-model review)

Order in Sniper. magic_server.cc logs "[SNIPER] Leaving ROI" (:360) and only then records the
roi-end snapshot (disablePerformance, :301), then logs "[SNIPER] Simulated" (:308). The stats
database runs with synchronous=OFF and journal_mode=MEMORY (stats.cc:78-79): a kill during
recordStats can leave the roi-end prefix row on disk with part of its values, which read as 0.
So the snapshot is complete only once "[SNIPER] Simulated" is logged.

The decision, one pure function verdict(log text, stats db path, returncode, asked window)
used by conclude() and by the tests and audit, never moving files:
  1. "[SNIPER] Simulated" logged after "Leaving ROI", and the database (opened read-only;
     sqlite3.DatabaseError counts as missing) holds a roi-end prefix. Otherwise not finished.
  2. No abort before "Leaving ROI": ABORT = *ERROR*, Aborted, Segmentation fault, core dumped,
     and run-sniper's "[SNIPER] ERROR: Process killed".
  3. Status: rc 'timeout' stays timeout; rc != 0 with 1 or 2 failing stays sniper-failed (keeps
     its two in-run retries); rc 0 or 'stopped' with 1 or 2 failing is the new status aborted,
     retried like sniper-failed. A fault after "Leaving ROI" keeps ok and records
     after_roi_fault; refcheck.py refuses such a run, now also for the run-sniper message.
  4. The measured window. For roi-icount runs (traces, and mixes under roi-restart), job.json
     records window_asked and window_measured (roi-end minus roi-begin instruction count). A
     window short of the asked count is recorded, not failed: Sniper ends the ROI at shutdown
     when a trace runs out (simulator.cc:232), which is how 51 single-trace jobs (P0.13) and
     the last-restart mixes (P0.10) ended. Whether a short window fails a job is the owner's
     call; collect prints the shortfall.

Where. tools/memory3d_sweep.py: verdict(); conclude() calls it, reading the database where it
is (sniper/ before filing, simulation/ after); wait_sniper stops on "[SNIPER] Simulated", not
"Leaving ROI"; ABORT moves here and refcheck.py imports it. adopt() goes through conclude() as
today.

docs/running A RESULT becomes "job.json is ok: roi-end in sim.stats.sqlite3, the Simulated line
logged, no abort before the ROI end". CLAUDE.md's "check sim.out and the log" is the owner's
call.

Expected effect. No reference reading moves; only statuses change. Audit below: one old job
(superseded) becomes aborted.

Check. Unit test on made-up job folders: clean; abort before Leaving ROI; Leaving ROI without
Simulated; no roi-end; database not yet filed; database missing; database corrupt; ROI closed
at shutdown with a short window; fault after the ROI. The audit calls verdict() on every job;
the reference set passes.

Audit (2026-12-16, every job.json marked ok under study/ outside refset/; scratch script):

    sweep              clean   roi-end, no sim.out   no roi-end   abort before / after ROI end
    isoarea-100mm2      333          129                  1               0 / 0
    loadsweep-100mm2     29            2                  0               0 / 0

The one job without roi-end is baseline-mixes-old-l3-8MB/mix8_long, the case above, already
superseded. Under the change it becomes aborted and nothing else moves. Under docs/running's
present rule (sim.out required) the 131 jobs without sim.out would not be results, though the
AGENTS.md readings use them; the change makes the rule match how results are read.
