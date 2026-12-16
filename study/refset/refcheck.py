#!/usr/bin/env python3
"""Compare a reference-set run with saved/ (docs/running REFERENCE SET).

  refcheck.py [RUN...]         compare runs/RUN (default current) with saved/; exit 1 on a mark.
                               Several runs: each single-core job is checked in each, and each
                               multi-core job by its mean over them (m below).
  refcheck.py --save [RUN]     write saved/ from runs/RUN
  refcheck.py --spread RUN...  write spread/ from 9 or more runs of every job with a saved run

Every statistic is a roi-begin to roi-end delta read with sniper_lib, the reads collect makes.
Every job is checked on HEADLINE, each summed over cores (a single-core job on those it has: no
mesh): the mean of m new runs must lie within t(n-1, 0.9995) * sd * sqrt(1/m + 1/n) of the
mean of the n spread runs, a 99.9% prediction interval. Its other statistics are printed when
they leave the spread runs' range, for reading only: per-core and rare statistics move between
identical runs (docs/changelog 2026-12-14 REFERENCE SET). Single-core jobs were once required to
match exactly; they no longer repeat exactly on rsgvm20, and the owner does not need exact
repeats (docs/decisions 2026-12-16). Wall-clock statistics are left out.
"""

import glob
import json
import os
import re
import statistics
import sys

D = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(D, '..', '..', 'tools'))
import sniper_lib  # noqa: E402

# Every job is checked on these, each summed over cores; a single-core job on those it has (owner, 2026-12-14).
HEADLINE = ['global.time', 'performance_model.instruction_count',
            'L1-D.load-misses-data', 'L1-D.store-misses-data',
            'L2.load-misses-data', 'L2.store-misses-data',
            'nuca-cache.read-misses', 'nuca-cache.write-misses',
            'dram.reads', 'dram.writes', 'dram.total-access-latency',
            'network.shmem-1.mesh.packets-in', 'network.shmem-1.mesh.total-delay',
            'network.shmem-1.mesh.contention-delay']
# Two-sided 99.9% Student t, by degrees of freedom.
T999 = {8: 5.041, 9: 4.781, 10: 4.587, 11: 4.437, 12: 4.318, 13: 4.221, 14: 4.140}

# Host wall-clock and memory: they differ between identical runs.
WALL = re.compile(r'walltime|ipstotal|ipscore|^vmem$')
# What an aborted run leaves in its log (common/misc/log.cc writes *ERROR*).
ABORT = re.compile(r'\*ERROR\*|Aborted|Segmentation fault|core dumped')


class Refused(Exception):
  pass


def read_job(jobdir):
  """Every statistic of one finished job, flattened to name[core] -> value."""
  with open(os.path.join(jobdir, 'job.json')) as fp:
    status = json.load(fp)['status']
  if status != 'ok':
    raise Refused('job status %s' % status)
  with open(os.path.join(jobdir, 'sniper.log'), errors='replace') as fp:
    m = ABORT.search(fp.read())
  if m:
    raise Refused('log has %r' % m.group(0))
  try:
    res = sniper_lib.get_results(resultsdir=os.path.join(jobdir, 'sniper', 'simulation'))['results']
  except Exception as e:  # no roi-end marker, missing sim.stats
    raise Refused('stats unreadable: %s' % e)
  out = {}
  for k, v in res.items():
    if WALL.search(k):
      continue
    if isinstance(v, list):
      for i, x in enumerate(v):
        out['%s[%d]' % (k, i)] = float(x)
    else:
      out[k] = float(v)
  return out


def read_run(run):
  root = os.path.join(D, 'runs', run)
  jobs = {}
  for jf in sorted(glob.glob(os.path.join(root, '**', 'job.json'), recursive=True)):
    jobdir = os.path.dirname(jf)
    jobs[os.path.relpath(jobdir, root).replace(os.sep, '__')] = jobdir
  if not jobs:
    sys.exit('no jobs under %s' % root)
  return jobs


def load(sub, name):
  path = os.path.join(D, sub, name + '.json')
  if not os.path.exists(path):
    return None
  with open(path) as fp:
    return json.load(fp)


def dump(sub, name, data):
  os.makedirs(os.path.join(D, sub), exist_ok=True)
  with open(os.path.join(D, sub, name + '.json'), 'w') as fp:
    json.dump(data, fp, indent=0, sort_keys=True)


def save(run):
  for name, jobdir in read_run(run).items():
    dump('saved', name, read_job(jobdir))
    print('saved', name)


def summed(st):
  """Per-core values summed over cores: name[i] -> name."""
  out = {}
  for k, v in st.items():
    base = re.sub(r'\[\d+\]$', '', k)
    out[base] = out.get(base, 0.0) + v
  return out


def spread(runs):
  per_job = {}
  for run in runs:
    for name, jobdir in read_run(run).items():
      try:
        st = read_job(jobdir)
      except Refused as e:  # a crashed run gives no spread sample (reports/008)
        print('%-70s %s REFUSED: %s' % (name, run, e))
        continue
      if load('saved', name) is not None:
        per_job.setdefault(name, []).append(summed(st))
  short = ['%s: %d good runs' % (name, len(sts)) for name, sts in per_job.items() if len(sts) - 1 not in T999]
  if short:  # checked before anything is written, so spread/ is never left half rewritten
    sys.exit('the spread needs 9 to 15 good runs of each job; nothing written:\n  ' + '\n  '.join(short))
  for name, sts in per_job.items():
    n = len(sts)
    keys = set.intersection(*(set(s) for s in sts))
    missing = [h for h in headline(sts[0]['ncores'], keys) if h not in keys]
    if missing:
      sys.exit('%s: no statistic %s' % (name, ', '.join(missing)))
    stats = {}
    for k in keys:
      vals = [s[k] for s in sts]
      stats[k] = {'mean': statistics.mean(vals), 'sd': statistics.stdev(vals),
                  'min': min(vals), 'max': max(vals)}
    dump('spread', name, {'n': n, 'stats': stats})
    print('spread', name, n, 'runs')


def headline(ncores, have):
  """HEADLINE, less the mesh statistics for a single-core job, which has no mesh."""
  if ncores > 1:
    return HEADLINE
  return [h for h in HEADLINE if not h.startswith('network.') or h in have]


def check(name, sp, news, ncores):
  n, m, ref = sp['n'], len(news), sp['stats']
  heads = headline(ncores, ref)
  factor = T999[n - 1] * (1.0 / m + 1.0 / n) ** 0.5
  mean = {k: statistics.mean(s[k] for s in news) for k in set.intersection(*(set(s) for s in news))}
  bad, lines = [], []
  for h in heads:
    if h not in mean:
      bad.append(h)
      lines.append('    %-48s missing' % h)
      continue
    r = ref[h]
    z = (mean[h] - r['mean']) / r['sd'] if r['sd'] else (0.0 if mean[h] == r['mean'] else float('inf'))
    if abs(z) > factor:
      bad.append(h)
    lines.append('    %-48s %+8.3f%%  %+6.2f sd%s' % (
      h, 100 * (mean[h] - r['mean']) / r['mean'] if r['mean'] else 0.0, z, '  MOVED' if abs(z) > factor else ''))
  outside = [k for k in sorted(ref) if k in mean and k not in HEADLINE
             and not ref[k]['min'] <= mean[k] <= ref[k]['max']]
  print('%-70s %-6s  %d run(s) vs %d, limit %.2f sd: %d of %d headline statistics moved; '
        '%d other statistics outside the spread runs\' range (not checked)' % (
          name, 'multi' if ncores > 1 else 'single', m, n, factor, len(bad), len(heads), len(outside)))
  print('\n'.join(lines))
  return bool(bad)


def compare(runs):
  marked = 0
  jobs = {}
  for run in runs:
    for name, jobdir in read_run(run).items():
      jobs.setdefault(name, []).append((run, jobdir))
  for name, entries in sorted(jobs.items()):
    old = load('saved', name)
    if old is None:
      print('%-70s NO SAVED RUN' % name)
      marked += 1
      continue
    news = []
    for run, jobdir in entries:
      try:
        news.append(read_job(jobdir))
      except Refused as e:
        print('%-70s %s REFUSED: %s' % (name, run, e))
        marked += 1
    if not news:
      continue
    sp = load('spread', name)
    if sp is None:
      print('%-70s NO SPREAD' % name)
      marked += 1
      continue
    if old['ncores'] == 1:  # one run at a time: a bad run is not averaged away
      marked += sum(check(name, sp, [summed(new)], 1) for new in news)
    else:
      marked += check(name, sp, [summed(new) for new in news], old['ncores'])
  return marked


def main():
  args = sys.argv[1:]
  if args[:1] == ['--save']:
    save(args[1] if len(args) > 1 else 'current')
  elif args[:1] == ['--spread']:
    if len(args) < 3:
      sys.exit('--spread needs at least two runs')
    spread(args[1:])
  else:
    sys.exit(1 if compare(args or ['current']) else 0)


if __name__ == '__main__':
  main()
