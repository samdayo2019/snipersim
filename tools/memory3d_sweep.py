#!/usr/bin/env python3
"""Run every memory3d design of a sweep through Sniper, at every placement.

A job is one (design, placement, workload). Each placement puts the memory3d
design at one level of the hierarchy (see memory3d_sniper.py --target):
dram (main memory), llc or l2 (l1d on request). A baseline job per workload
runs the CPU config unchanged, so results can be normalized.

Each placement is built to a fixed budget, so designs compete on what their
technology delivers within it:
  dram  iso-capacity: --capacity-gb (default 32 GB) built from slices over
        --channels channels; area, bandwidth and energy follow. Or iso-footprint
        with --footprint-mm2: as many slices as fit; capacity follows.
  llc   iso-area: as many slices as fit in --cache-area-mm2 (default: memory3d's
        area for 64 MB of SRAM, its AMD V-Cache model); capacity follows.
  l2    iso-area: --cache-area-mm2 / --cores per core.
A design whose slice is larger than the budget is recorded as does-not-fit.
Extra baseline sram64: the baseline with a 64 MB SRAM LLC (V-Cache's capacity)
at the baseline LLC latency + 4 cycles (AMD's published V-Cache L3 latency cost).

  plan     list the jobs that would run
  run      run the jobs that have not finished, N at a time (resumable)
  collect  gather every finished job into one CSV

Layout, for a sweep folder <root>/<sweep>/memory3d/<variant>/runs/<design>/:
  <root>/<sweep>/sniper/<placement>/<variant>/<design>/<workload>/
      memory3d.cfg    generated config
      sniper/         Sniper output (memory3d-energy.json inside)
      job.json        command, exit code, run time
  <root>/baseline/<workload>/  the same, without a memory3d config

Workloads come from a TSV file: name, roi ("hooks" if the binary marks its
region of interest, else "none"), command. Each job runs in its own folder
holding a symlink tree of <workloads>/<name>/input/, with the command's first word
resolved to <workloads>/<name>/bin/<word>.

A workload with roi "trace" is a recorded single-thread SIFT trace: name, "trace",
the .sift file (relative to the TSV), the number of instructions to use. It is
replayed on one core (the l2 budget is still split over --cores). A trace of at
least --warmup + --detailed instructions warms the caches for --warmup, then is
measured for --detailed; a shorter one is measured whole, from cold caches.
Traces whose .sift file is missing are skipped.

A workload with roi "mix" runs several traces at once, one per core (as many
cores as traces): name, "mix", how the run ends (run-sniper --sim-end: first;
last-restart reruns short traces until every one has finished once, which can end the run
before the measured window does; roi-restart reruns them until the window ends, reports/009),
warmup and measured instructions summed over
all cores, then the .sift files (comma-separated, relative to the TSV). Speedup is
the geometric mean over cores of each core's instruction rate vs. the baseline's.

--stop-after-roi stops Sniper once the measured window ends, instead of letting it
fast-forward through the rest of the trace (the window's stats are written then).
"""

import argparse
import csv
import glob
import hashlib
import json
import math
import os
import re
import shlex
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

SNIPER_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRIDGE = os.path.join(SNIPER_ROOT, 'tools', 'memory3d_sniper.py')
PLACEMENTS = ('dram', 'llc', 'l2', 'l1d')
DEFAULT_PLACEMENTS = ('dram', 'llc', 'l2')
# memory3d's area for 64 MB of SRAM (repos/memory3d/examples/real_memories/amd-v-cache.yaml):
# the cache area budget, in the same units as the designs' slice areas.
VCACHE_AREA_MM2 = 5.602761780875841
BASELINES = {'baseline': [],
             'sram64': ['-c', 'perf_model/nuca/cache_size=65536', '-c', 'perf_model/nuca/data_access_time=24'],
             # Server-class DDR5: 8 controllers (8 DIMM channels, 614 GB/s) instead of 1 (76.8 GB/s).
             'ddr5x8': ['-c', 'perf_model/dram/num_controllers=8']}


def log(msg):
  print('[%s] %s' % (time.strftime('%Y-%m-%d %H:%M:%S'), msg), flush=True)


def read_workloads(path, only):
  out = []
  with open(path) as fp:
    for line in fp:
      if not line.strip() or line.startswith('#'):
        continue
      name, roi, cmd = line.rstrip('\n').split('\t', 2)
      if not only or name in only:
        w = dict(name=name, roi=roi, cmd=cmd)
        here = os.path.dirname(os.path.abspath(path))
        if roi == 'trace':
          sift, n = cmd.split('\t')
          w.update(cmd=os.path.join(here, sift), instructions=int(n))
        elif roi == 'mix':
          end, warm, detailed, sifts = cmd.split('\t')
          w.update(end=end, warmup=int(warm), detailed=int(detailed),
                   traces=[os.path.join(here, f) for f in sifts.split(',')])
        out.append(w)
  if only and len(out) != len(only):
    sys.exit('unknown workload(s): %s' % ', '.join(set(only) - {w['name'] for w in out}))
  missing = [w['name'] for w in out if w['roi'] == 'trace' and not os.path.isfile(w['cmd'])
             or w['roi'] == 'mix' and not all(map(os.path.isfile, w['traces']))]
  if missing:
    print('skipping %d trace(s) whose .sift file is missing: %s' % (len(missing), ' '.join(missing)),
          file=sys.stderr)
  return [w for w in out if w['name'] not in missing]


def find_designs(root, sweeps, designs=None):
  """Yield (sweep, variant, design, folder) for every memory3d run folder."""
  for sim in sorted(glob.glob(os.path.join(root, '*', 'memory3d', '*', 'runs', '*', 'simulator.json'))):
    folder = os.path.dirname(sim)
    parts = os.path.relpath(folder, root).split(os.sep)
    sweep, variant, design = parts[0], parts[2], parts[4]
    if (not sweeps or sweep in sweeps) and (not designs or design in designs):
      yield sweep, variant, design, folder


def plan(args):
  workloads = read_workloads(args.workloads, args.only_workloads)
  jobs = []
  for b in args.baselines:
    for w in workloads:
      jobs.append(dict(kind='baseline', baseline=b, workload=w, placement=b,
                       outdir=os.path.join(args.root, b, w['name'])))
  for placement in args.placements:
    for sweep, variant, design, folder in find_designs(args.root, args.sweeps, args.designs):
      for w in workloads:
        jobs.append(dict(kind='memory3d', workload=w, placement=placement, sweep=sweep,
                         variant=variant, design=design, m3d=folder,
                         outdir=os.path.join(args.root, sweep, 'sniper', placement, variant,
                                             design, w['name'])))
  return jobs


def job_done(job):
  try:
    with open(os.path.join(job['outdir'], 'job.json')) as fp:
      return json.load(fp).get('status') in ('ok', 'does-not-fit')
  except (OSError, ValueError):
    return False


def measure_args(args, w):
  """roi: the app's whole ROI in detailed mode (caches warm while fast-forwarding
  to it), or the whole program if it has no ROI markers: every run does the same
  work, so speedup is a ratio of simulated time. window: an instruction window
  (roi-icount), whose position and thread mix vary between configurations.
  A trace is always a window from its start (see roi_script)."""
  if args.measure == 'roi' and w['roi'] not in ('trace', 'mix'):
    return ['--roi'] if w['roi'] == 'hooks' else []
  extra = []
  if w['roi'] in ('trace', 'mix'):
    extra = ['-c', 'core/hook_periodic_ins/ins_global=%d' % TRACE_LEAD_IN]   # so the lead-in ends on time
  return ['--roi-script', '--no-cache-warming', '-s', roi_script(args, w)] + extra


# A warmup or measured region that starts at instruction 0 leaves the core in its
# 1-IPC fast-forward model (no caches, no memory): skip this many instructions first.
TRACE_LEAD_IN = 10000


def trace_warms(args, w):
  return w['instructions'] >= args.warmup + args.detailed


def roi_script(args, w):
  if w['roi'] == 'mix':
    return 'roi-icount:%d:%d:%d' % (TRACE_LEAD_IN, w['warmup'], w['detailed'])
  if w['roi'] == 'trace':
    # Long enough: warm the caches, then measure. Else the whole trace from
    # cold caches, as the short-lived process it is. One thread, so every
    # configuration measures the same instructions.
    n = w['instructions']
    if trace_warms(args, w):
      return 'roi-icount:%d:%d:%d' % (TRACE_LEAD_IN, args.warmup, args.detailed)
    return 'roi-icount:%d:0:%d' % (TRACE_LEAD_IN, n - TRACE_LEAD_IN)
  start = 'roi+0' if w['roi'] == 'hooks' else str(args.no_roi_start)
  return 'roi-icount:%s:%d:%d' % (start, args.warmup, args.detailed)


def bridge_config(args, job, cfg):
  cmd = [sys.executable, BRIDGE, 'config', job['m3d'], '--target', job['placement'],
         '-o', cfg, '--core-ghz', str(args.core_ghz)]
  cmd += ['--wire-ns-per-mm', str(args.wire_ns_per_mm)]
  if job['placement'] == 'dram':
    cmd += ['--channels', str(args.channels), '--controller-delay-ns', str(args.controller_delay_ns)]
    cmd += (['--footprint-mm2', str(args.footprint_mm2)] if args.footprint_mm2
            else ['--capacity-gb', str(args.capacity_gb)])
  elif job['placement'] == 'llc':
    cmd += ['--area-mm2', str(args.cache_area_mm2), '--max-cache-mb', str(args.llc_max_mb)]
  elif job['placement'] == 'l2':
    cmd += ['--area-mm2', str(args.cache_area_mm2 / args.cores), '--max-cache-mb', str(args.l2_max_mb)]
  res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
  return res.returncode, res.stdout


def read_cfg(path):
  """A generated .cfg as {section/key: value}, without comments and without
  the [memory3d] section (energy constants and built slices, not simulated)."""
  vals, section = {}, ''
  with open(path) as fp:
    for line in fp:
      line = line.split('#', 1)[0].strip()
      if line.startswith('['):
        section = line.strip('[]')
      elif '=' in line and section != 'memory3d':
        k, v = (x.strip() for x in line.split('=', 1))
        vals[section + '/' + k] = v
  return vals


def cfg_stale(old_path, new_path, rel=0.03):
  """Whether a run made with old_path simulated something other than new_path
  asks for: a key differs, or a number by more than rel. The LLC's NUCA
  bandwidth only counts below 1 TB/s (above, it never limits)."""
  a, b = read_cfg(old_path), read_cfg(new_path)
  if a.keys() != b.keys():
    return True
  for k in a:
    if a[k] == b[k]:
      continue
    try:
      x, y = float(a[k]), float(b[k])
    except ValueError:
      return True
    if k == 'perf_model/nuca/bandwidth' and min(x, y) >= 1000:
      continue
    if abs(x - y) > rel * max(abs(x), abs(y)):
      return True
  return False


def live_snipers():
  """{simdir: (pid, elapsed s)} of every run-sniper running, e.g. ones left
  running by a runner that was stopped. Each pid leads its process group."""
  out = subprocess.run(['ps', '-eo', 'pid=,etimes=,args='], stdout=subprocess.PIPE, text=True).stdout
  live = {}
  for line in out.splitlines():
    pid, etimes, cmd = line.split(None, 2)
    words = cmd.split()
    if any(w.endswith('run-sniper') for w in words[:2]) and '-d' in words:
      live[words[words.index('-d') + 1]] = (int(pid), int(etimes))
  return live


def orphan_done(out):
  """A Sniper run that ended with no runner left to record it (its log is newer
  than any job.json, which is then a failed earlier attempt's)."""
  log, rec = os.path.join(out, 'sniper.log'), os.path.join(out, 'job.json')
  try:
    if os.path.exists(rec) and os.path.getmtime(rec) >= os.path.getmtime(log):
      return False
    with open(log, errors='replace') as fp:
      return any(line.startswith('[SNIPER] End') for line in fp)
  except OSError:
    return False


def gone(pid):
  try:
    os.kill(pid, 0)
    return False
  except ProcessLookupError:
    return True


def sim_dir(args, out):
  """Where Sniper writes a job's output: <out>/sniper, or with --local-dir a
  folder there, filed into <out>/sniper when the run ends (file_sim_dir).
  Sniper's stats database takes minutes to set up on NFS with many banks."""
  if not args.local_dir:
    return os.path.join(out, 'sniper')
  return os.path.join(args.local_dir, hashlib.sha1(out.encode()).hexdigest()[:16], 'sniper')


def file_sim_dir(args, out):
  local = sim_dir(args, out)
  if not args.local_dir or not os.path.isdir(local):
    return
  simdir = os.path.join(out, 'sniper')
  subprocess.call(['rm', '-rf', simdir], stderr=subprocess.DEVNULL)
  subprocess.check_call(['cp', '-r', local, simdir])
  subprocess.call(['rm', '-rf', os.path.dirname(local)], stderr=subprocess.DEVNULL)


def adopt(args, job, pid, elapsed):
  """Finish a job whose Sniper is already running or has ended (pid None),
  left by a stopped runner: wait for it, then record it as run_job would. If
  its config is not what the bridge makes now, kill it and return None so the
  job runs afresh."""
  out = job['outdir']
  if job['kind'] == 'memory3d':
    cfg = os.path.join(out, 'memory3d.cfg')
    new = cfg + '.new'
    rc, msg = bridge_config(args, job, new)
    if rc != 0 or cfg_stale(cfg, new):
      if pid:
        os.killpg(pid, signal.SIGKILL)
        while not gone(pid):
          time.sleep(5)
      if os.path.exists(new):
        os.remove(new)
      return None
    os.replace(cfg, os.path.join(out, 'memory3d.v1.cfg'))
    os.replace(new, cfg)                     # same simulation; newer [memory3d] accounting
  info = dict(job={k: v for k, v in job.items() if k != 'workload'}, workload=job['workload']['name'],
              started=time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(time.time() - elapsed)),
              adopted=True)
  t0 = time.time() - elapsed
  t_adopt = time.time()                      # a paused job's wait does not count toward its timeout
  rc = None
  if pid:
    try:
      os.killpg(pid, signal.SIGCONT)         # resume it if it was paused (SIGSTOP) to free cores
    except ProcessLookupError:
      pass
  while pid and not gone(pid):
    if time.time() - t_adopt > args.timeout:
      os.killpg(pid, signal.SIGKILL)
      rc = 'timeout'
    time.sleep(30)
  if rc is None:                             # not our child: read the outcome from its log
    with open(os.path.join(out, 'sniper.log'), errors='replace') as fp:
      rc = 0 if any(line.startswith('[SNIPER] End') for line in fp) else 'lost'
  info.update(returncode=rc, seconds=round(time.time() - t0, 1))
  for d in glob.glob(os.path.join(out, 'run*')):
    subprocess.call(['rm', '-rf', d], stderr=subprocess.DEVNULL)
  file_sim_dir(args, out)
  return conclude(args, job, info, rc)


def run_job(args, job):
  w = job['workload']
  out = job['outdir']
  simdir = os.path.join(out, 'sniper')
  live = live_snipers().get(sim_dir(args, out))
  if live or orphan_done(out):
    info = adopt(args, job, *(live or (None, 0)))
    if info:
      return info
  # A fresh run folder per attempt: on NFS, files of a just-killed run can
  # linger (.nfs*) and keep the old folder from being removed.
  rundir = os.path.join(out, 'run-%d-%d' % (os.getpid(), threading.get_ident()))
  os.makedirs(out, exist_ok=True)
  for d in [simdir] + glob.glob(os.path.join(out, 'run*')):
    subprocess.call(['rm', '-rf', d], stderr=subprocess.DEVNULL)
  if args.local_dir:
    subprocess.call(['rm', '-rf', os.path.dirname(sim_dir(args, out))], stderr=subprocess.DEVNULL)
  if os.path.exists(simdir):                 # could not be removed: move it aside
    os.rename(simdir, '%s.stale-%d' % (simdir, time.time()))
  os.makedirs(rundir, exist_ok=True)
  info = dict(job={k: v for k, v in job.items() if k != 'workload'}, workload=w['name'],
              started=time.strftime('%Y-%m-%d %H:%M:%S'))

  cores = {'trace': 1, 'mix': len(w.get('traces', ()))}.get(w['roi'], args.cores)
  # The fork's base config sets total_cores = 1 after -n, so set it again.
  cfgs = shlex.split(args.cpu_config) + ['-c', 'general/total_cores=%d' % cores]
  if job['kind'] == 'memory3d':
    cfg = os.path.join(out, 'memory3d.cfg')
    rc, msg = bridge_config(args, job, cfg)
    if rc != 0:
      info.update(status='does-not-fit' if 'does not fit' in msg else 'config-failed', output=msg)
      return finish(out, info)
    cfgs += ['-c', cfg] + shlex.split(args.post_config)
  else:
    cfgs += BASELINES[job['baseline']]

  if w['roi'] == 'trace':
    app = ['--traces=' + w['cmd']]
  elif w['roi'] == 'mix':
    app = ['--traces=' + ','.join(w['traces']), '--sim-end=' + w['end']]
  else:
    wdir = os.path.join(args.workload_root, w['name'])
    # Real folders holding symlinks to the input files: some apps reject a
    # symlinked folder (ferret's database), and new files stay in the job.
    subprocess.check_call(['cp', '-rs', os.path.join(wdir, args.input_subdir) + '/.', rundir])
    app = shlex.split(w['cmd'])
    app = ['--', os.path.join(wdir, 'bin', app[0])] + app[1:]
  cmd = ([os.path.join(SNIPER_ROOT, 'run-sniper'), '-n', str(cores), '-d', sim_dir(args, out),
          ] + measure_args(args, w) + cfgs + app)
  info['command'] = cmd
  # Thread pools sized from the host CPU count (240 here) overflow the
  # simulated cores: OpenMP (freqmine) and VIPS (vips).
  env = dict(os.environ, OMP_NUM_THREADS=str(args.cores), IM_CONCURRENCY=str(args.cores))
  t0 = time.time()
  with open(os.path.join(out, 'sniper.log'), 'w') as fp:
    # Own session, so a timeout kills Sniper, the frontend and the app together.
    p = subprocess.Popen(cmd, cwd=rundir, stdout=fp, stderr=subprocess.STDOUT, env=env,
                         start_new_session=True)
    try:
      rc = wait_sniper(args, p, out)
    finally:
      try:
        os.killpg(p.pid, signal.SIGKILL)
      except ProcessLookupError:
        pass
      p.wait()
  info.update(returncode=rc, seconds=round(time.time() - t0, 1))
  subprocess.call(['rm', '-rf', rundir], stderr=subprocess.DEVNULL)
  file_sim_dir(args, out)
  return conclude(args, job, info, rc)


def wait_sniper(args, p, out):
  """Sniper's exit code, 'timeout', or with --stop-after-roi 'stopped' once the
  measured window has ended and its roi-end snapshot is written (roi_complete)."""
  t0 = time.time()
  while True:
    try:
      return p.wait(timeout=30)
    except subprocess.TimeoutExpired:
      pass
    if time.time() - t0 > args.timeout:
      return 'timeout'
    if args.stop_after_roi and roi_complete(out):
      time.sleep(10)
      return p.poll() if p.poll() is not None else 'stopped'


def conclude(args, job, info, rc):
  """Record a finished Sniper run: status, and the memory3d energy report."""
  out = job['outdir']
  simdir = os.path.join(out, 'sniper')
  stats = os.path.join(simdir, 'simulation', 'sim.stats.sqlite3')
  with open(os.path.join(out, 'sniper.log'), errors='replace') as fp:
    log = fp.read()
  unfiled = os.path.join(simdir, 'sim.stats.sqlite3')
  if (job['workload']['roi'] in ('trace', 'mix') and not os.path.exists(stats)
      and verdict(log, unfiled, rc)['status'] == 'ok'):
    # A trace with a corrupt tail crashes Sniper there (or --stop-after-roi
    # stopped it), and run-sniper then leaves the stats unfiled: file them as
    # it does after a clean exit.
    os.makedirs(os.path.dirname(stats), exist_ok=True)
    for f in glob.glob(os.path.join(simdir, 'sim.*')):
      os.rename(f, os.path.join(os.path.dirname(stats), os.path.basename(f)))
  info.update(verdict(log, stats, rc))
  if info['status'] != 'ok':
    return finish(out, info)
  if job['kind'] == 'memory3d':
    res = subprocess.run([sys.executable, BRIDGE, 'energy', simdir, '--json',
                          '--m3d-cfg', os.path.join(out, 'memory3d.cfg')],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if res.returncode != 0:
      info.update(status='energy-failed', output=res.stderr[-2000:])
      return finish(out, info)
  return finish(out, info)


# What an aborted run leaves in its log: Sniper's LOG_PRINT_ERROR (common/misc/log.cc) and
# run-sniper's report of the signal that killed Sniper.
ABORT = re.compile(r'\*ERROR\*|Aborted|Segmentation fault|core dumped|\[SNIPER\] ERROR: Process killed')
LEAVE = '[SNIPER] Leaving ROI'
# Logged after the roi-end snapshot is written; "Leaving ROI" comes before it (magic_server.cc).
SIMULATED = '[SNIPER] Simulated'
ASKED = re.compile(r'\[ROI-ICOUNT\] Detailed region of (\d+) instructions')


def roi_ended(log):
  """The measured window ended and its roi-end snapshot is written."""
  leave = log.find(LEAVE)
  return leave >= 0 and log.find(SIMULATED, leave) >= 0


def roi_window(db):
  """Instructions from roi-begin to roi-end, summed over cores, or None when the
  database is missing, unreadable or has no roi-end. Sniper writes only non-zero
  values (common/misc/stats.cc), so a missing value is 0."""
  if not os.path.exists(db):
    return None
  try:
    con = sqlite3.connect('file:%s?mode=ro' % db, uri=True)
    try:
      pre = dict(con.execute('SELECT prefixname, prefixid FROM prefixes'))
      if 'roi-end' not in pre:
        return None
      (name,) = con.execute("SELECT nameid FROM names WHERE objectname = 'performance_model'"
                            " AND metricname = 'instruction_count'").fetchone() or (None,)
      count = lambda p: con.execute('SELECT COALESCE(SUM(value), 0) FROM `values`'
                                    ' WHERE prefixid = ? AND nameid = ?', (pre[p], name)).fetchone()[0]
      return count('roi-end') - (count('roi-begin') if 'roi-begin' in pre else 0)
    finally:
      con.close()
  except sqlite3.DatabaseError:
    return None


def verdict(log, db, rc):
  """Status of a finished Sniper run and what job.json records about it (docs/changelog RUN STATUS):
  ok when the roi-end snapshot is written and in the database and no abort came before
  the ROI end. Otherwise timeout, sniper-failed (non-zero exit), or aborted (exit 0 or
  stopped by the sweep). A shorter window than asked is recorded, not failed."""
  window = roi_window(db) if roi_ended(log) else None
  abort = ABORT.search(log)
  leave = log.find(LEAVE)
  if window is not None and not (abort and abort.start() < leave):
    out = dict(status='ok')
    if rc != 0:
      out['after_roi_exit'] = rc             # e.g. Sniper's deadlock check after the window
    if abort:
      out['after_roi_fault'] = abort.group(0)
    asked = ASKED.search(log)
    if asked:
      out.update(window_asked=int(asked.group(1)), window_measured=window)
    return out
  if rc == 'timeout':
    return dict(status='timeout')
  return dict(status='aborted' if rc in (0, 'stopped') else 'sniper-failed')


def roi_complete(out):
  try:
    with open(os.path.join(out, 'sniper.log'), errors='replace') as fp:
      return roi_ended(fp.read())
  except OSError:
    return False


def finish(out, info):
  with open(os.path.join(out, 'job.json'), 'w') as fp:
    json.dump(info, fp, indent=2)
  return info


def cmd_plan(args):
  jobs = plan(args)
  todo = [j for j in jobs if not job_done(j)]
  by = {}
  for j in jobs:
    by[j['placement']] = by.get(j['placement'], 0) + 1
  print('%d jobs (%s), %d still to run' % (len(jobs), ', '.join('%s %d' % kv for kv in by.items()),
                                           len(todo)))
  if args.verbose:
    for j in todo:
      print(j['outdir'])


def job_status(job):
  try:
    with open(os.path.join(job['outdir'], 'job.json')) as fp:
      return json.load(fp).get('status')
  except (OSError, ValueError):
    return None


def cmd_run(args):
  jobs = [j for j in plan(args) if not job_done(j) and job_status(j) not in args.skip_status]
  # Baselines first, then interleave placements and workloads so partial
  # results cover the whole space early.
  # Runs left running by a stopped runner first, so they are picked up at once.
  live = live_snipers()
  # Then workload-major: each workload on every design before the next, so
  # partial results compare all designs on the same workloads.
  jobs.sort(key=lambda j: (sim_dir(args, j['outdir']) not in live, j['kind'] != 'baseline',
                           j['workload']['name'], j.get('design', ''), j['placement']))
  log('%d jobs to run, %d at a time' % (len(jobs), args.parallel))
  done = [0]
  failed = [0]

  def one(job):
    if job_done(job):                          # finished since the plan (e.g. by another runner)
      return
    # Sniper crashes now and then for no reason a rerun repeats (allocator
    # limits, rare segfaults), so retry failed simulations; a timeout would
    # only time out again.
    for attempt in range(1 + args.retries):
      try:
        info = run_job(args, job)
      except Exception:                        # never let one job take a worker down
        info = finish(job['outdir'], dict(status='runner-error', error=traceback.format_exc()[-2000:]))
      if info['status'] not in ('sniper-failed', 'aborted', 'runner-error'):
        break
    if attempt:
      info['attempts'] = attempt + 1
      finish(job['outdir'], info)
    done[0] += 1
    if info['status'] != 'ok':
      failed[0] += 1
    log('%d/%d %s %s (%s s) %s' % (done[0], len(jobs), info['status'], job['placement'],
                                    info.get('seconds', '-'), os.path.relpath(job['outdir'], args.root)))

  with ThreadPoolExecutor(args.parallel) as ex:
    list(ex.map(one, jobs))
  log('finished: %d ok, %d failed' % (done[0] - failed[0], failed[0]))


def sniper_metrics(simdir):
  sys.path.insert(0, os.path.join(SNIPER_ROOT, 'tools'))
  import sniper_lib
  res = sniper_lib.get_results(resultsdir=os.path.join(simdir, 'simulation'))
  st = res['results']
  ssum = lambda k: float(sum(st[k])) if isinstance(st.get(k), list) else float(st.get(k, 0))
  t = st['global.time'] * 1e-15
  instr = ssum('performance_model.instruction_count')
  per_core = st['performance_model.instruction_count']
  per_core = per_core if isinstance(per_core, list) else [per_core]
  return dict(sim_time_s=t, instructions=instr, core_instructions=';'.join('%d' % n for n in per_core),
              ips=instr / t if t else None,
              dram_reads=ssum('dram.reads'), dram_writes=ssum('dram.writes'))


def memory3d_info(cfg):
  """The [memory3d] section of a generated config: built capacity, area, ..."""
  out, on = {}, False
  with open(cfg) as fp:
    for line in fp:
      line = line.strip()
      if line.startswith('['):
        on = line == '[memory3d]'
      elif on and '=' in line:
        k, v = (x.strip() for x in line.split('=', 1))
        out[k] = v.strip('"')
  return out


def cmd_collect(args):
  jobs = plan(args)
  base = {}
  rows = []
  for j in jobs:
    if not job_done(j):
      continue
    key = dict(sweep=j.get('sweep'), variant=j.get('variant'), design=j.get('design'),
               placement=j['placement'], workload=j['workload']['name'])
    with open(os.path.join(j['outdir'], 'job.json')) as fp:
      info = json.load(fp)
    status = info['status']
    asked, got = info.get('window_asked'), info.get('window_measured')
    if asked and got < 0.999 * asked:        # beyond the 0.1% bound (owner, 2026-12-14)
      print('short window: %.1fM of %.1fM %s' % (got / 1e6, asked / 1e6, os.path.relpath(j['outdir'], args.root)))
    if status == 'does-not-fit':
      rows.append(dict(key, status=status))
      continue
    simdir = os.path.join(j['outdir'], 'sniper')
    m = sniper_metrics(simdir)
    if j['kind'] == 'baseline':
      base[(j['baseline'], j['workload']['name'])] = m
      continue
    with open(os.path.join(simdir, 'memory3d-energy.json')) as fp:
      e = json.load(fp)
    mi = memory3d_info(os.path.join(j['outdir'], 'memory3d.cfg'))
    row = dict(key, status=status, **m,
               # under ~1 us for 100M instructions: Sniper's ROI timing broke (see RUNS.md)
               timing_suspect=m['sim_time_s'] < 1e-6,
               slices=mi.get('instances'), built_capacity_mb=mi.get('capacity_mb'),
               simulated_capacity_mb=mi.get('simulated_capacity_mb'), wire_ns=mi.get('wire_ns'),
               memory_energy_J=e['memory_energy_J'], memory_avg_power_W=e['memory_avg_power_W'],
               memory_energy_per_instruction_pJ=e['memory_energy_per_instruction_pJ'],
               memory_area_mm2=e['memory_area_mm2'], instances=e['instances'],
               avg_dram_access_latency_ns=e.get('avg_dram_access_latency_ns'))
    for k, v in e['dynamic_energy_J'].items():
      row['dyn_' + k] = v
    for k, v in e['static_energy_J'].items():
      row['static_' + k] = v
    for k, v in e['counts'].items():
      row['count_' + k] = v
    rows.append(row)
  mixes = {w['name'] for w in read_workloads(args.workloads, args.only_workloads) if w['roi'] == 'mix'}
  for r in rows:
    for name in BASELINES:
      b = base.get((name, r['workload']))
      if r['workload'] in mixes:
        # Each core's instruction rate vs. the same core's in the baseline,
        # geometric mean over cores; throughput: all cores' instructions.
        ok = b and b['sim_time_s'] and r.get('sim_time_s')
        if ok:
          ratios = [(x / r['sim_time_s']) / (y / b['sim_time_s'])
                    for x, y in zip(map(float, r['core_instructions'].split(';')),
                                    map(float, b['core_instructions'].split(';')))]
          r['speedup_vs_' + name] = (math.exp(sum(map(math.log, ratios)) / len(ratios))
                                     if all(ratios) else None)
          r['throughput_vs_' + name] = r['ips'] / b['ips']
        else:
          r['speedup_vs_' + name] = r['throughput_vs_' + name] = None
      elif args.measure == 'roi':
        # Same work (whole ROI or program) in every run: a ratio of simulated time.
        ok = b and b['sim_time_s'] and r.get('sim_time_s')
        r['speedup_vs_' + name] = b['sim_time_s'] / r['sim_time_s'] if ok else None
      else:
        # Same instruction count: a ratio of instruction throughput.
        r['speedup_vs_' + name] = r['ips'] / b['ips'] if b and b['ips'] and r.get('ips') else None
  keys = []
  for r in rows:
    keys += [k for k in r if k not in keys]
  out = args.output or os.path.join(args.root, 'results.csv')
  with open(out, 'w', newline='') as fp:
    wr = csv.DictWriter(fp, fieldnames=keys)
    wr.writeheader()
    wr.writerows(rows)
  print('%d rows (%d baselines) -> %s' % (len(rows), len(base), out))


def main():
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument('command', choices=('plan', 'run', 'collect'))
  p.add_argument('--root', default=os.path.join(SNIPER_ROOT, 'memory_design_sweeps'),
                 help='folder holding the sweeps (default: memory_design_sweeps)')
  p.add_argument('--sweeps', nargs='*', help='only these sweep folders (default: all)')
  p.add_argument('--designs', nargs='*', help='only these design folder names (default: all)')
  p.add_argument('--placements', nargs='*', default=list(DEFAULT_PLACEMENTS), choices=PLACEMENTS)
  p.add_argument('--baselines', nargs='*', default=list(BASELINES), choices=list(BASELINES))
  p.add_argument('--capacity-gb', type=float, default=32,
                 help='dram placement, iso-capacity: total capacity built from slices (default 32)')
  p.add_argument('--footprint-mm2', type=float,
                 help='dram placement, iso-footprint instead: as many slices as fit in this area '
                      '(e.g. the CPU die the memory is stacked on); capacity follows')
  p.add_argument('--cache-area-mm2', type=float, default=VCACHE_AREA_MM2,
                 help='llc (and l2, split per core), iso-area: area budget (default: memory3d\'s '
                      'area for 64 MB SRAM, %.2f mm^2)' % VCACHE_AREA_MM2)
  p.add_argument('--llc-max-mb', type=float, default=2048, help='llc: simulated capacity cap')
  p.add_argument('--l2-max-mb', type=float, default=512, help='l2: simulated capacity cap per core')
  p.add_argument('--wire-ns-per-mm', type=float, default=0.1,
                 help='round-trip wire delay to tiled slices per mm of the tile side (default 0.1)')
  p.add_argument('--workload-root', default='/nfs/pool0/sadayo24/sniper-workloads/parsec')
  p.add_argument('--workloads', help='workload TSV (default: <workload-root>/workloads-simsmall.tsv)')
  p.add_argument('--only-workloads', nargs='*', help='only these workloads')
  p.add_argument('--cores', type=int, default=8,
                 help='simulated cores; more than the workloads\' threads, so none share a core')
  p.add_argument('--core-ghz', type=float, default=5.1,
                 help='core clock of the CPU config, for cache cycle counts (default 5.1)')
  p.add_argument('--cpu-config',
                 default='-caddress_translation_schemes/baseline -c dram_configs/ddr5_4800 '
                         '-c scheduler/type=pinned',
                 help='run-sniper options for the CPU and backing DRAM, as one string')
  p.add_argument('--channels', type=int, default=8, help='dram placement: memory3d slices as channels')
  p.add_argument('--post-config', default='',
                 help='run-sniper options added after the generated memory3d config (memory3d jobs '
                      'only), e.g. to split its channels over several controllers')
  p.add_argument('--controller-delay-ns', type=float, default=15.0,
                 help='dram placement: controller + PHY delay (default 15, as ddr5_4800)')
  p.add_argument('--measure', choices=('roi', 'window'), default='roi',
                 help='roi (default): whole ROI, or whole program without ROI markers; '
                      'window: --warmup/--detailed instruction window after the ROI starts')
  p.add_argument('--input-subdir', default='input-simsmall',
                 help='input folder inside <workload-root>/<name>/ (default input-simsmall)')
  p.add_argument('--warmup', type=int, default=1000000000,
                 help='cache-warming (cache-only) instructions after the ROI starts, so large caches fill')
  p.add_argument('--detailed', type=int, default=100000000, help='detailed instructions after warmup')
  p.add_argument('--no-roi-start', type=int, default=1000000000,
                 help='workloads without ROI markers: instructions to fast-forward first')
  p.add_argument('--parallel', type=int, default=48)
  p.add_argument('--local-dir',
                 help='run: Sniper writes here (e.g. /dev/shm/m3d-sweep), then the output is '
                      'copied to the job folder; for NFS job folders')
  p.add_argument('--timeout', type=float, default=24 * 3600, help='seconds per job')
  p.add_argument('--retries', type=int, default=2, help='reruns of a failed simulation (not of a timeout)')
  p.add_argument('--stop-after-roi', action='store_true',
                 help='stop Sniper when the measured window ends, not at the end of the trace')
  p.add_argument('--skip-status', nargs='*', default=[],
                 help='run: leave jobs whose last attempt ended so (e.g. timeout) for later')
  p.add_argument('-o', '--output', help='collect: CSV path')
  p.add_argument('-v', '--verbose', action='store_true')
  args = p.parse_args()
  args.root = os.path.abspath(args.root)
  args.workloads = args.workloads or os.path.join(args.workload_root, 'workloads-simsmall.tsv')
  {'plan': cmd_plan, 'run': cmd_run, 'collect': cmd_collect}[args.command](args)


if __name__ == '__main__':
  main()
