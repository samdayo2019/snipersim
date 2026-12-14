# Host cores are counted only among CPUs 0-83

Problem. With general/num_host_cores=0 (the default), Sniper counts the CPUs in its affinity mask
but loops only to the constant _SC_NPROCESSORS_ONLN, which glibc defines as 84, not to the
machine's CPU count. A process pinned to CPUs 84 and above counts 0 host cores.

Where. common/misc/config.cc:68

    for(UInt32 cpu = 0; cpu < _SC_NPROCESSORS_ONLN; ++cpu)

Evidence. Load sweep jobs under `taskset -c 96-111` sat at 0% CPU until killed
(study/loadsweep-100mm2, 2026-12-10). With -c general/num_host_cores=8 the same
jobs ran to completion.

Failing case. `taskset -c 96-111 run-sniper -n 8 ...` with no num_host_cores: 0 host cores, the
barrier (common/system/barrier_sync_server.cc:336) releases no thread, the run hangs.

Effect on the readings. None on finished runs; every finished run set num_host_cores. The fix
removes a hang that a missing flag causes.

Fix. Count with CPU_COUNT(&mask); fall back to sysconf(_SC_NPROCESSORS_ONLN) when
sched_getaffinity fails. Check: a run pinned to 96-111 with no num_host_cores finishes and logs
16 host cores; a run unpinned reports the machine's count as before.
