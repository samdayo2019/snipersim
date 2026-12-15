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

DESIGN

    common/misc/config.cc:63-73: replace the loop with m_knob_num_host_cores = CPU_COUNT(&mask).
    CPU_COUNT counts every set bit of the cpu_set_t (glibc 2.28, sched.h; g++ defines
    _GNU_SOURCE; the file already uses cpu_set_t and CPU_ISSET). The sysconf branch on a failed
    sched_getaffinity stays. Print the count once at start-up
    ("[SNIPER] Host cores: N", in the run's log), so the check can read it.

    What the count does: it feeds only doRelease(getNumHostCores())
    (common/system/barrier_sync_server.cc:336), the number of simulated-core threads released at
    a time. No script or config reads it.

    Effect, num_host_cores unset: pinned to CPUs 96-111, 16 instead of 0 (the hang); pinned to
    80-95, 16 instead of 4; unpinned on rsgvm19 (128 CPUs, nproc --all), 128 instead of 84.
    Runs that set num_host_cores do not change. The iso-area runs set neither taskset nor
    num_host_cores (455 of 459 job.json files); they have 1 or 8 simulated cores, and releasing
    min(cores, 84) or min(cores, 128) threads is the same, so they would not change either. A run
    with more than 84 simulated cores and num_host_cores unset would change its thread release,
    and with it the order shared models are updated in.

    Check: (1) "[SNIPER] Host cores:" reads 4 pinned to 96-99, 16 pinned to 80-95, 128 unpinned,
    each with num_host_cores unset; (2) ag_u_git_status pinned to 96-99 with num_host_cores unset
    finishes (before: hangs at 0% CPU); (3) the reference set within its spread. The reference
    set sets num_host_cores, so (3) shows only that nothing else moved.
