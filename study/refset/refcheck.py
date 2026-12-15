#!/usr/bin/env python3
"""Compare a reference-set run with saved/ (docs/running REFERENCE SET, reports/006).

  refcheck.py [RUN]            compare runs/RUN (default current) with saved/; exit 1 on a mark
  refcheck.py --save [RUN]     write saved/ from runs/RUN
  refcheck.py --spread RUN...  write spread/ from several runs of the multi-core jobs

Every statistic is a roi-begin to roi-end delta read with sniper_lib, the reads collect makes.
A single-core job must match saved/ exactly; a multi-core job may move each statistic by its
spread, the range over the spread runs widened by half again (reports/007). Wall-clock
statistics are left out.
"""

import glob
import json
import os
import re
import sys

D = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(D, '..', '..', 'tools'))
import sniper_lib  # noqa: E402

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


def spread(runs):
  per_job = {}
  for run in runs:
    for name, jobdir in read_run(run).items():
      st = read_job(jobdir)
      if st['ncores'] > 1:
        per_job.setdefault(name, []).append(st)
  for name, sts in per_job.items():
    keys = set.intersection(*(set(s) for s in sts))
    dump('spread', name, {k: 1.5 * (max(s[k] for s in sts) - min(s[k] for s in sts)) for k in keys})
    print('spread', name, len(sts), 'runs')


def compare(run):
  marked = 0
  for name, jobdir in read_run(run).items():
    old = load('saved', name)
    if old is None:
      print('%-70s NO SAVED RUN' % name)
      marked += 1
      continue
    try:
      new = read_job(jobdir)
    except Refused as e:
      print('%-70s REFUSED: %s' % (name, e))
      marked += 1
      continue
    multi = old['ncores'] > 1
    allow = load('spread', name) if multi else {}
    if multi and allow is None:
      print('%-70s NO SPREAD (multi-core)' % name)
      marked += 1
      continue
    bad = []
    for k in sorted(set(old) | set(new)):
      if k not in old or k not in new:
        bad.append((k, old.get(k), new.get(k)))
      elif abs(new[k] - old[k]) > allow.get(k, 0.0):
        bad.append((k, old[k], new[k]))
    t_old, t_new = old['global.time'], new['global.time']
    print('%-70s %s  global.time %+.4f%%  %d of %d statistics moved%s' % (
      name, 'multi ' if multi else 'single', 100 * (t_new - t_old) / t_old, len(bad), len(old),
      ' beyond spread' if multi else ''))
    for k, a, b in bad[:10]:
      print('    %-60s %s -> %s' % (k, a, b))
    marked += bool(bad)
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
    sys.exit(1 if compare(args[0] if args else 'current') else 0)


if __name__ == '__main__':
  main()
