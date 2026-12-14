#!/usr/bin/env python3
"""Partial results of the iso-area (100 mm2) main-memory sweep, readable while it runs.

  python3 peek.py            # text summary
  python3 peek.py --json F   # also write the dashboard's data to F

Reads finished job folders directly (not memory3d_sweep collect, which is slow) and
caches each job's numbers in .peek-cache.json, so reruns only read new jobs.
"""
import argparse, glob, json, math, os, re, sys, time

R = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, '/nfs/pool0/sadayo24/snipersim-l3fix/tools')
import sniper_lib

CACHE = os.path.join(R, '.peek-cache.json')
TECH = lambda d: 'TSV' if d.startswith('tsv') else 'HB' if d.startswith('hybrid') else 'M3D'
gm = lambda v: math.exp(sum(map(math.log, v)) / len(v)) if v else None


def stats(simdir):
  r = sniper_lib.get_results(resultsdir=os.path.join(simdir, 'simulation'))['results']
  s = lambda k: float(sum(r[k])) if isinstance(r.get(k), list) else float(r.get(k, 0))
  t = r['global.time'] * 1e-15
  ins = r['performance_model.instruction_count']
  ins = ins if isinstance(ins, list) else [ins]
  acc = s('dram.total-accesses-data') + s('dram.total-accesses-metadata')
  return dict(t=t, ins=[float(x) for x in ins],
              lat_ns=s('dram.total-access-latency') * 1e-6 / acc if acc else None,
              gbs=(s('dram.reads') + s('dram.writes')) * 64 / t / 1e9 if t else None)


def cfg_info(path):
  out = {}
  for line in open(path):
    m = re.match(r'\s*(instances|capacity_mb|peak_bandwidth_gbps)\s*=\s*([0-9.eE+]+)', line)
    if m:
      out[m.group(1)] = float(m.group(2))
  return out


def read_job(f):
  d = os.path.dirname(f)
  j = json.load(open(f))
  if j.get('status') != 'ok':
    return dict(status=j.get('status'))
  row = dict(status='ok', seconds=j.get('seconds'), **stats(os.path.join(d, 'sniper')))
  e = os.path.join(d, 'sniper', 'memory3d-energy.json')
  if os.path.exists(e):
    e = json.load(open(e))
    row.update(energy_J=e['memory_energy_J'], power_W=e['memory_avg_power_W'],
               area_mm2=e['memory_area_mm2'], **cfg_info(os.path.join(d, 'memory3d.cfg')))
  return row


def load():
  cache = {}
  if os.path.exists(CACHE):
    try:
      cache = json.load(open(CACHE))
    except ValueError:
      pass
  files = glob.glob(R + '/*/sniper/dram/*/*/*/job.json') + glob.glob(R + '/baseline/*/job.json')
  todo = []
  for f in files:
    m = os.path.getmtime(f)
    if f not in cache or cache[f]['mtime'] != m:
      todo.append((f, m))

  def one(fm):
    try:
      return fm, read_job(fm[0])
    except Exception as ex:                      # a job being written right now
      return fm, dict(status='unreadable', error=str(ex)[:200])

  for (f, m), row in map(one, todo):              # serial: sniper_lib hangs in threads
    if row['status'] != 'unreadable':
      cache[f] = dict(mtime=m, row=row)
  tmp = CACHE + '.tmp'
  json.dump(cache, open(tmp, 'w'))
  os.replace(tmp, CACHE)
  runs = {}
  for f, c in cache.items():
    if f not in files:
      continue
    d = os.path.dirname(f)
    w = os.path.basename(d)
    if '/baseline/' in f:
      key = 'baseline'
    else:
      parts = os.path.relpath(d, R).split('/')     # sweep/sniper/dram/variant/design/workload
      key = parts[3] + '/' + parts[4]
    runs[(key, w)] = c['row']
  return runs


def summarize(runs):
  mixes = lambda w: w.startswith('mix')
  base = {w: r for (d, w), r in runs.items() if d == 'baseline' and r['status'] == 'ok'}
  designs = sorted({d for d, w in runs if d != 'baseline'},
                   key=lambda d: ({'TSV': 0, 'HB': 1, 'M3D': 2}[TECH(d.split('/')[1])], d))
  traces = sorted({w for d, w in runs if not mixes(w)})
  mixnames = sorted({w for d, w in runs if mixes(w)})
  out = dict(generated=time.strftime('%Y-%m-%d %H:%M'), designs=[], cells=[],
             baselines={w: dict(lat_ns=b['lat_ns'], gbs=b['gbs'], t=b['t']) for w, b in base.items()})
  for d in designs:
    name = d.split('/')[1]
    rows = {w: r for (dd, w), r in runs.items() if dd == d}
    ok = {w: r for w, r in rows.items() if r['status'] == 'ok'}
    any_ok = next(iter(ok.values()), {})
    info = dict(design=d, name=name, variant=d.split('/')[0], tech=TECH(name),
                capacity_gb=any_ok.get('capacity_mb', 0) / 1024 or None,
                bw_tbs=any_ok.get('peak_bandwidth_gbps', 0) / 1000 or None,
                area_mm2=any_ok.get('area_mm2'),
                failed=sorted(w for w, r in rows.items() if r['status'] not in ('ok', None)))
    for w, r in ok.items():
      b = base.get(w)
      if mixes(w):
        sp = gm([(x / r['t']) / (y / b['t']) for x, y in zip(r['ins'], b['ins'])]) if b else None
      else:
        sp = b['t'] / r['t'] if b else None
      out['cells'].append(dict(design=d, workload=w, mix=mixes(w), speedup=sp, lat_ns=r['lat_ns'],
                               gbs=r['gbs'], power_W=r.get('power_W'),
                               nj_per_kins=r.get('energy_J', 0) * 1e9 / (sum(r['ins']) / 1e3) if r.get('energy_J') else None))
    tr = [c for c in out['cells'] if c['design'] == d and not c['mix'] and c['speedup']]
    mx = [c for c in out['cells'] if c['design'] == d and c['mix'] and c['speedup']]
    info.update(n_traces=len(tr), n_mixes=len(mx),
                speedup_traces=gm([c['speedup'] for c in tr]),
                speedup_mixes=gm([c['speedup'] for c in mx]),
                lat_ns=gm([c['lat_ns'] for c in tr if c['lat_ns']]),
                power_W=gm([c['power_W'] for c in tr if c['power_W']]))
    out['designs'].append(info)
  # Geomeans over different subsets of traces are not comparable; also give
  # each design's geomean over the traces every design with results has done.
  have = [i for i in out['designs'] if i['n_traces']]
  common = set(traces)
  for i in have:
    common &= {c['workload'] for c in out['cells'] if c['design'] == i['design'] and not c['mix'] and c['speedup']}
  out['common_traces'] = sorted(common)
  for i in out['designs']:
    v = [c['speedup'] for c in out['cells'] if c['design'] == i['design'] and c['workload'] in common]
    i['speedup_common'] = gm(v) if common and len(v) == len(common) else None
  out['progress'] = dict(
    traces_ok=sum(1 for (d, w), r in runs.items() if not mixes(w) and r['status'] == 'ok'),
    mixes_ok=sum(1 for (d, w), r in runs.items() if mixes(w) and r['status'] == 'ok'),
    failed=sum(1 for r in runs.values() if r['status'] not in ('ok', None)),
    traces_total=23 * (len(designs) + 1), mixes_total=4 * (len(designs) + 1),
    n_designs=len(designs), traces=traces, mixes=mixnames)
  return out


def text(s):
  p = s['progress']
  print('iso-area 100 mm2 sweep, %s: traces %d/%d ok, mixes %d/%d ok, %d failed' % (
    s['generated'], p['traces_ok'], p['traces_total'], p['mixes_ok'], p['mixes_total'], p['failed']))
  print('common traces (done by every design with results): %d %s' % (len(s['common_traces']), ' '.join(s['common_traces'])))
  f = lambda v, p='%.3f': p % v if v is not None else '-'
  print('%-4s %-46s %8s %8s %4s %8s %8s %8s %3s %8s %7s' % (
    'tech', 'design', 'cap GB', 'BW TB/s', 'n', 'speedup', 'common', 'lat ns', 'nmx', 'mix sp', 'mem W'))
  for i in s['designs']:
    print('%-4s %-46s %8s %8s %4d %8s %8s %8s %3d %8s %7s%s' % (
      i['tech'], i['name'][:46], f(i['capacity_gb'], '%.1f'), f(i['bw_tbs'], '%.0f'), i['n_traces'],
      f(i['speedup_traces']), f(i['speedup_common']), f(i['lat_ns'], '%.1f'), i['n_mixes'],
      f(i['speedup_mixes']), f(i['power_W'], '%.0f'), '  FAILED: ' + ','.join(i['failed']) if i['failed'] else ''))



def write_csvs(s, outdir):
  """designs.csv, cells.csv and progress.csv for the dashboard."""
  import csv
  os.makedirs(outdir, exist_ok=True)
  r4 = lambda v, n=4: round(v, n) if isinstance(v, float) else v
  cols = ['design', 'tech', 'variant', 'capacity_gb', 'bit_density_gb_mm2', 'peak_bw_tbs', 'bw_density_tbs_mm2',
          'n_traces', 'speedup_common', 'speedup_all', 'lat_ns', 'mem_power_w', 'n_mixes', 'speedup_mixes']
  with open(os.path.join(outdir, 'designs.csv'), 'w', newline='') as fp:
    w = csv.writer(fp)
    w.writerow(cols)
    for i in s['designs']:
      a = i['area_mm2'] or 100.0
      label = i['name'] + (' (' + i['variant'] + ')' if i['name'] == 'tsv_pl_r512_c256_m4_d1' else '')
      w.writerow([label, i['tech'], i['variant'], r4(i['capacity_gb'], 2),
                  r4(i['capacity_gb'] / a if i['capacity_gb'] else None, 5),
                  r4(i['bw_tbs'], 2), r4(i['bw_tbs'] / a if i['bw_tbs'] else None, 4),
                  i['n_traces'], r4(i['speedup_common']), r4(i['speedup_traces']), r4(i['lat_ns'], 2),
                  r4(i['power_W'], 2), i['n_mixes'], r4(i['speedup_mixes'])])
  names = {i['design']: i['name'] + (' (' + i['variant'] + ')' if i['name'] == 'tsv_pl_r512_c256_m4_d1' else '')
           for i in s['designs']}
  with open(os.path.join(outdir, 'cells.csv'), 'w', newline='') as fp:
    w = csv.writer(fp)
    w.writerow(['design', 'tech', 'workload', 'kind', 'speedup', 'lat_ns', 'gbs', 'ddr5_lat_ns', 'ddr5_gbs'])
    tech = {i['design']: i['tech'] for i in s['designs']}
    for c in s['cells']:
      b = s['baselines'].get(c['workload'], {})
      w.writerow([names[c['design']], tech[c['design']], c['workload'], 'mix' if c['mix'] else 'trace', r4(c['speedup']),
                  r4(c['lat_ns'], 2), r4(c['gbs'], 3), r4(b.get('lat_ns'), 2), r4(b.get('gbs'), 3)])
  p = s['progress']
  with open(os.path.join(outdir, 'progress.csv'), 'w', newline='') as fp:
    w = csv.writer(fp)
    w.writerow(['as_of', 'traces_ok', 'traces_total', 'mixes_ok', 'mixes_total', 'failed', 'common_traces'])
    w.writerow([s['generated'], p['traces_ok'], p['traces_total'], p['mixes_ok'], p['mixes_total'], p['failed'],
                len(s['common_traces'])])


if __name__ == '__main__':
  ap = argparse.ArgumentParser()
  ap.add_argument('--json')
  ap.add_argument('--csv-dir', help='write the dashboard CSVs here')
  a = ap.parse_args()
  s = summarize(load())
  text(s)
  if a.json:
    json.dump(s, open(a.json, 'w'), indent=1)
  if a.csv_dir:
    write_csvs(s, a.csv_dir)
