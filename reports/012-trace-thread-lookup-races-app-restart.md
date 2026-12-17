A roi-restart run can segfault looking up its trace thread
==========================================================
On every memory access a core scans TraceManager::m_threads without a lock. When an app restarts,
another core's thread appends to that vector under m_lock; if the append grows the vector, the
scanning core reads the freed buffer and segfaults. P0.14.

Where. common/core/memory_subsystem/parametric_dram_directory_msi/memory_manager.cc:582-587
(the lookup), common/trace_frontend/trace_manager.cc:557-566 (getTraceThread, no lock) and :198
(m_threads.push_back, under m_lock, reached from signalDone -> newThread on a restart).

    TraceThread *trace_thread = Sim()->getTraceManager()->getTraceThread(app_id, thread_id);
    if (trace_thread->getCurrentSiftReader() == trace_thread->getKernelSiftReader()
        && Sim()->getMimicOS()->isUserspaceMimicosEnabled())
    {
        skip_translation = true;
    }

The lookup's result is used only when userspace MimicOS is on. mimicos.cc:54 reads
general/enable_userspace_mimicos once at start; every study run has it "false" (sim.cfg
[general] block, e.g. scratch c3/root/c1).

Evidence. Both crashes come at the first append that grows the vector, when the old buffer is
freed (libstdc++ doubles: 8 -> 16, 64 -> 128).

    study/refset/runs/r20c/ddr5x8/codex_n08_ref/sniper.log (8 copies, rsgvm20 build of c3c1533)
      lines 247-332  Creating new application with app id = 0 .. 7     (8 threads)
      line 372       Creating new application with app id = 2           (9th: grows 8 -> 16)
      line 374       [SNIPER] Internal exception: Segmentation fault. Access Address = 0x751edd
      backtrace      trace_manager.cc:TraceManager::getTraceThread:562
                     memory_manager.cc:...MemoryManager::coreInitiateMemoryAccess:584

    full-size check-3 run c2 (64 copies, 330M + 660M, scratch c3/root/c2, not kept)
      65 "Creating new application" lines; the 65th (app id = 36) grows 64 -> 128
      next line      [SNIPER] Internal exception: Segmentation fault. Access Address = 0x4d18b
      backtrace      trace_thread.h:TraceThread::getThread:218
                     memory_manager.cc:...MemoryManager::coreInitiateMemoryAccess:584
                     trace_thread.cc:TraceThread::handleInstructionWarmup:867

Failing case. 1 of 21 8-copy runs and 1 of 3 full-size 64-copy runs on rsgvm20. Every
roi-restart run passes through such an append; it crashes only when another core is inside the
scan at that moment and the freed memory has been reused.

Effect on the readings. None on a run that finishes: the lookup changes no state, and with
userspace MimicOS off its result is never used. A crashed run gives no reading, so the fault
costs runs, not accuracy. Host time: the scan is linear in m_threads, which never shrinks (a
stopped thread stays), and the full-size runs c1 and c3 created 222-224 threads, so late in
those runs every access scans up to about 220 entries; the fix removes that.

Fix (design, not built). Test the MimicOS flag first, and look the thread up only when it is on:

    if (Sim()->getMimicOS()->isUserspaceMimicosEnabled())
    {
        TraceThread *trace_thread = Sim()->getTraceManager()->getTraceThread(app_id, thread_id);
        if (trace_thread->getCurrentSiftReader() == trace_thread->getKernelSiftReader())
            skip_translation = true;
    }

skip_translation takes the same value in every case. With userspace MimicOS off no core reads
m_threads on a memory access. Expected on the reference set: nothing moves beyond its spread;
the 8-copy jobs stop crashing (1 in 21 before; a clean set of runs shows only that it is rarer).

Not fixed, and outside the study's configuration:
- With userspace MimicOS on, the race stays. Locking getTraceThread would deadlock
  createTraceBasedApplication (trace_manager.cc:272-289 holds m_lock and calls it) and would put a
  global lock on every access.
- Other unlocked loops over m_threads: Progress::record (progress.cc:58-59; off, the
  progress_trace filename is empty), TraceManager::accessMemory (core.cc:480, only for accesses
  that carry a data buffer: magic_server.cc string reads, syscall and pthread emulation; trace
  accesses pass NULL), and SIM_CMD_CONTEXT_SWITCH (magic_server.cc:202, userspace MimicOS only).
  These are rare in our runs; none appears in a crash.
- TraceManager::endApplication (trace_manager.cc:362) iterates m_threads while signalDone, called
  inside the loop, can restart an app and append to it. It runs only for apps with more than one
  thread; ours have one.

Second-model review (2026-12-17): agrees on the cause (use after free of the vector's old buffer
on a growing push_back), that the change removes the per-access reader with userspace MimicOS off,
and that it changes no simulated value. It asked to confirm the config key (done above). A full
fix for the userspace-on path would keep a TraceThread pointer per thread, set once in newThread,
so the hot path never scans m_threads; not needed for the study.
