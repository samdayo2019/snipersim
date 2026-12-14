#!/usr/bin/env python3
"""Bridge between memory3d (repos/memory3d) and Sniper.

memory3d models one memory ("slice") at circuit level and exports
`dram-timing.json`, `simulator.json` and `throughput.json`. This tool turns
those into a Sniper configuration and, after a simulation, combines Sniper's
access counts with memory3d's energies into a memory energy/power report.

Subcommands
  config  memory3d design YAML or run folder -> Sniper .cfg
  energy  Sniper output folder (made with a generated .cfg) -> energy report
  run     config + run-sniper + energy in one step

Targets
  dram  the memory replaces main memory, on Sniper's detailed "ddr" model.
        Each Sniper channel is one memory3d slice.
  llc   the memory replaces the last-level cache (L3 or NUCA), e.g. V-cache.
  l2    the memory replaces each core's private L2 cache.
  l1d   the memory replaces each core's private L1 data cache.

The generated .cfg carries a [memory3d] section with every value the energy
step needs, so Sniper's own sim.cfg in the output folder is self-describing.
"""

import argparse
import datetime
import json
import math
import os
import re
import shlex
import subprocess
import sys

SNIPER_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_MEMORY3D = os.path.join(SNIPER_ROOT, 'repos', 'memory3d')
LINE_BYTES = 64          # Sniper's DDR model is hardcoded for 64-byte lines
PORT_CTRL_WIRES = 32     # address + command wires per slice port (as PyTorchSim-3D area.slice_port)
PORT_VDD = 0.75          # V, logic supply driving the port links
LINK_PROFILES = (('tsv', 'tsv'), ('hybrid_bond', 'hybrid_bond'), ('m3d_10nm', 'm3d_10nm'), ('m3d', 'm3d'))
OUTPUT_FILES = ('dram-timing.json', 'simulator.json', 'throughput.json')
# Sweep run folders (memory3d explore/sweep) have no throughput.json; the same
# data is in result.json under metrics.throughput.
REQUIRED_FILES = OUTPUT_FILES[:2]


def die(msg):
  print('memory3d_sniper: error: ' + msg, file=sys.stderr)
  sys.exit(1)


def warn(msg):
  print('memory3d_sniper: warning: ' + msg, file=sys.stderr)


def utc_stamp():
  return datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%SZ')


# ---------------------------------------------------------------------------
# memory3d side
# ---------------------------------------------------------------------------

def memory3d_python(args):
  if args.memory3d_python:
    return args.memory3d_python
  if os.environ.get('MEMORY3D_PYTHON'):
    return os.environ['MEMORY3D_PYTHON']
  venv = os.path.join(args.memory3d, '.venv', 'bin', 'python')
  if os.path.exists(venv):
    return venv
  die('no memory3d Python found. Create it with:\n'
      '  cd %s && python3 -m venv .venv && .venv/bin/pip install -e .\n'
      'or pass --memory3d-python / set MEMORY3D_PYTHON.' % args.memory3d)


def run_memory3d(args, design, outdir):
  """Run `memory3d run` on a design YAML into a new folder."""
  cmd = [memory3d_python(args), '-m', 'memory3d', 'run', os.path.abspath(design),
         '--output-dir', outdir, '--no-pass-files']
  if args.data_activity is not None:
    cmd += ['--data-activity', str(args.data_activity)]
  print('[memory3d] ' + ' '.join(shlex.quote(c) for c in cmd), file=sys.stderr)
  res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
  if res.returncode != 0:
    sys.stderr.write(res.stdout + res.stderr)
    die('memory3d run failed for %s' % design)
  return outdir


def resolve_memory3d_result(args):
  """Return a folder holding memory3d's output formats."""
  src = args.design
  if os.path.isdir(src):
    missing = [f for f in REQUIRED_FILES if not os.path.exists(os.path.join(src, f))]
    if not any(os.path.exists(os.path.join(src, f)) for f in ('throughput.json', 'result.json')):
      missing.append('throughput.json or result.json')
    if missing:
      die('%s is not a complete memory3d run folder (missing %s)' % (src, ', '.join(missing)))
    return src
  if not os.path.exists(src):
    die('no such design or run folder: %s' % src)
  stem = os.path.splitext(os.path.basename(src))[0]
  outdir = args.memory3d_output or os.path.join(
    args.workdir, '%s-%s' % (utc_stamp(), stem), 'memory3d')
  if os.path.exists(outdir) and os.listdir(outdir):
    die('memory3d output folder %s exists and is not empty' % outdir)
  os.makedirs(os.path.dirname(outdir) or '.', exist_ok=True)
  return run_memory3d(args, src, outdir)


def load_memory3d(folder):
  data = {}
  for f in REQUIRED_FILES:
    with open(os.path.join(folder, f)) as fp:
      data[f.split('.')[0].replace('-', '_')] = json.load(fp)
  path = os.path.join(folder, 'throughput.json')
  if os.path.exists(path):
    with open(path) as fp:
      data['throughput'] = json.load(fp)
  else:
    with open(os.path.join(folder, 'result.json')) as fp:
      data['throughput'] = json.load(fp)['metrics']['throughput']
  return data


# ---------------------------------------------------------------------------
# Mapping memory3d -> Sniper
# ---------------------------------------------------------------------------

def log2_ceil(n):
  return max(0, int(math.ceil(math.log2(n)))) if n > 1 else 0


def is_pow2(n):
  return n >= 1 and (n & (n - 1)) == 0


def fmt(x):
  """Sniper config float: picosecond resolution is all the model keeps."""
  return ('%.3f' % x).rstrip('0').rstrip('.') if x else '0'


def peak_bandwidth_gbps(m3d, open_row):
  ops = m3d['throughput']['operations']
  op = ops.get('row_hit_read') if open_row else None
  op = op or ops['first_read']
  return op['bandwidth_gb_per_s']


def wire_ns(area_mm2, args):
  """Round-trip wire delay to slices tiled over a square of area_mm2: the mean
  Manhattan distance from its center is side/2 each way. memory3d times one
  slice; the distribution wiring between many slices is not in its results."""
  return math.sqrt(max(0.0, area_mm2)) * args.wire_ns_per_mm


def slice_port(design, access_bytes):
  """One slice's own port as memory3d designs it (at the slice's bottom, one
  access wide: word_width = 8 x access_bytes, plus address/command wires), with
  the vertical-link pitch and capacitance of the design's bonding technology
  (memory3d link_profiles, chosen by the design-name prefix): links, area
  (mm^2) and wire energy (pJ/bit). memory3d leaves this area out of the slice."""
  name = next((n for prefix, n in LINK_PROFILES if design.startswith(prefix)), None)
  if name is None:
    warn('no vertical-link profile for %s; its port area and energy are left out' % design)
    return dict(links=0, area_mm2=0.0, pJ_bit=0.0)
  sys.path.insert(0, os.path.join(DEFAULT_MEMORY3D, 'src'))
  from memory3d.link_profiles import get_vertical_link_profile
  prof = get_vertical_link_profile(name)
  links = int(8 * access_bytes) + PORT_CTRL_WIRES
  return dict(links=links, area_mm2=links * prof.footprint_area_m2 * 1e6,
              pJ_bit=0.5 * prof.capacitance_f * PORT_VDD ** 2 * 1e12)


def slice_mm2(sim):
  """A slice's footprint with its port."""
  return sim['slice_area_mm2'] + slice_port(sim['design_name'], sim['access_bytes'])['area_mm2']


def slices_in_area(sim, area_mm2):
  n = int(area_mm2 // slice_mm2(sim))
  if n < 1:
    die('one slice with its port (%g mm^2) does not fit in %g mm^2' % (slice_mm2(sim), area_mm2))
  return n


def simulated_cache_kb(n, sim, args):
  """Capacity Sniper simulates for n slices: rounded down to a power of two
  (set indexing) and capped at --max-cache-mb (Sniper allocates every line).
  Capacity above the workloads' footprint changes no hit rate."""
  kb = int(min(n * sim['slice_capacity_MB'], args.max_cache_mb) * 1024)
  return 1 << int(math.floor(math.log2(kb)))


def dram_mapping(m3d, args):
  """Map memory3d slices onto the channels of Sniper's detailed DDR model.

  Each channel holds `per_channel` slices. Each slice is one bank group of
  banks_per_slice banks with its own interface, so the channel's data bus
  carries per_channel x the slice bandwidth and tCCD applies per slice (bank
  group). A line wider than a slice's access is read from `gang` slices side
  by side, as a DIMM gangs its chips: each holds access_bytes of every line and
  page_size_bytes of every row, and the gang moves as one slice gang x as wide
  with one slice's timing (one bank group per gang)."""
  t = m3d['dram_timing']['timing_ns']
  sim = m3d['simulator']
  open_row = t.get('tRCD') is not None
  access_bytes = sim['access_bytes']
  gang = max(1, int(math.ceil(LINE_BYTES / access_bytes)))
  banks = int(sim['banks_per_slice'])
  if not is_pow2(banks):
    warn('%d banks is not a power of two; Sniper interleaves with %d address bits'
         % (banks, log2_ceil(banks)))
  if not is_pow2(args.channels):
    die('--channels must be a power of two (got %d)' % args.channels)

  per_channel = gang
  built = None                                     # slices built, when not what is simulated
  bw_units = None                                  # gangs per channel whose bandwidth the bus carries
  if args.footprint_mm2:
    # Iso-footprint: every slice that fits in the area, a whole number of
    # gangs per channel. Sniper's address mapping needs a power of two per
    # channel, so it simulates the smallest one that is not less than that,
    # and sets the channel's data bus to the bandwidth of the slices that fit.
    # Peak bandwidth is then exact. Bank-level parallelism is overstated by
    # less than 2x; rounding down instead would also cap bandwidth, since
    # each simulated bank group issues at most one access per tCCD_L.
    # Capacity, area and energy count every built slice.
    fit = int(args.footprint_mm2 // slice_mm2(sim)) // (args.channels * gang) * gang
    if fit < gang:
      die('%d slices of %g mm^2 do not fit in %g mm^2 (a gang of %d per channel)'
          % (args.channels * gang, slice_mm2(sim), args.footprint_mm2, gang))
    built = fit * args.channels
    bw_units = fit // gang
    per_channel = 1 << int(math.ceil(math.log2(fit)))
  elif args.capacity_gb:
    total = args.capacity_gb * 1024 / sim['slice_capacity_MB']
    per_channel = int(total // args.channels)
    if per_channel < 1 or not is_pow2(per_channel) or per_channel * args.channels != total:
      die('%g GB of %g MB slices over %d channels is not a power of two per channel'
          % (args.capacity_gb, sim['slice_capacity_MB'], args.channels))
  if per_channel % gang:
    die('%d slices per channel cannot be ganged %d at a time' % (per_channel, gang))
  units = per_channel // gang                      # ganged slices (bank groups) per channel
  bw_units = bw_units or units
  bw = peak_bandwidth_gbps(m3d, open_row) * gang   # GB/s per gang
  bus_bits = int(round(access_bytes * 8)) * per_channel
  speed = int(round(bw * bw_units * 8 * 1000 / bus_bits))   # MT/s so that speed*width = channel bw
  if speed < 1:
    die('memory3d bandwidth %.3g GB/s is too low to map' % bw)
  tccd_s = t['tCCD_S']
  tccd_l = t['tCCD_L']
  n = built or per_channel * args.channels
  area = n * slice_mm2(sim)
  extra_ns = wire_ns(area / args.channels, args)

  if open_row:
    page_lines = max(1, int(sim['page_size_bytes'] * gang // LINE_BYTES))
    if not is_pow2(page_lines):
      page_lines = 1 << int(math.floor(math.log2(page_lines)))
      warn('page rounded down to %d lines for Sniper address mapping' % page_lines)
    ddr = dict(
      bank_open_delay=t['tRCD'],            # ACT -> column
      bank_close_delay=t['tRP'],            # precharge on a row conflict
      access_cost=t['tCL'],                 # column read on an open row
      write_access_cost=t['tWR'],           # column write on an open row
      bank_keep_open=args.bank_keep_open_ns,
      open_row_policy='true',
    )
  else:
    # Atomic access (SRAM, RRAM, gain cell): no row buffer. Every access pays
    # tAA, and the bank stays busy for the rest of its cycle (tRC - tAA),
    # modeled as an always-closing "precharge".
    page_lines = 1
    ddr = dict(
      bank_open_delay=0,
      bank_close_delay=max(0.0, t['tRC'] - t['tAA']),
      access_cost=t['tAA'],
      write_access_cost=sim['write_latency_ns'],
      bank_keep_open=0,
      open_row_policy='false',
    )

  ddr.update(
    num_banks=banks * units,
    num_bank_groups=units,                 # one group per gang of slices (tCCD_L within it)
    num_ranks=1,
    num_channels=args.channels,
    data_bus_width=bus_bits,
    dram_speed=speed,
    dram_page_size=page_lines,
    intercommand_delay=tccd_l,
    intercommand_delay_short=tccd_s if units == 1 else LINE_BYTES / (bw * bw_units),
    intercommand_delay_long=tccd_l,
    controller_delay=args.controller_delay_ns + extra_ns,
    refresh_interval=args.refresh_interval_ns,
    refresh_length=args.refresh_length_ns,
    constant_time_policy='false',
    selective_constant_time_policy='false',
    address_mapping='open_page',
  )
  bits = dict(channel_bits=log2_ceil(args.channels), rank_bits=0,
              bank_bits=log2_ceil(banks * units), page_size_bits=log2_ceil(page_lines))
  info = dict(open_row=open_row, bursts_per_line=gang, gang=gang, bandwidth_gbps=bw * bw_units * args.channels,
              capacity_mb=sim['slice_capacity_MB'] * n, slices=n, area_mm2=area, wire_ns=extra_ns,
              simulated_capacity_mb=sim['slice_capacity_MB'] * per_channel * args.channels)
  return ddr, bits, info


def emit_dram_cfg(m3d, args):
  ddr, bits, info = dram_mapping(m3d, args)
  sim = m3d['simulator']
  out = []
  out.append('[perf_model/dram]')
  out.append('type = ddr')
  out.append('num_controllers = 1')
  out.append('controllers_interleaving = 0')
  out.append('direct_access = false')
  out.append('latency = %s   # unused by the ddr model' % fmt(sim['read_latency_ns']))
  out.append('per_controller_bandwidth = %s   # GB/s, informational (%d slices)'
             % (fmt(info['bandwidth_gbps']), info['slices']))
  out.append('chips_per_dimm = 1')
  out.append('dimms_per_controller = %d' % args.channels)
  out.append('localdram_size = %d   # MB' % max(1, int(info['capacity_mb'])))
  out.append('')
  out.append('[perf_model/dram/queue_model]')
  out.append('enabled = true')
  out.append('')
  out.append('[perf_model/dram/ddr]')
  for k, v in ddr.items():
    out.append('%s = %s' % (k, fmt(v) if isinstance(v, float) else v))
  out.append('')
  out.append('[perf_model/dram/ddr/open_page]')
  for k, v in bits.items():
    out.append('%s = %d' % (k, v))
  return out, info


def emit_llc_cfg(m3d, args):
  sim = m3d['simulator']
  if not args.core_ghz:
    die('--target llc needs --core-ghz (the L3 is timed in core clock cycles)')
  n = slices_in_area(sim, args.area_mm2) if args.area_mm2 else args.slices
  area = n * slice_mm2(sim)
  extra_ns = wire_ns(area, args)
  rd = int(math.ceil((sim['read_latency_ns'] + extra_ns) * args.core_ghz))
  size_kb = simulated_cache_kb(n, sim, args) if args.area_mm2 else int(sim['slice_capacity_MB'] * 1024 * n)
  # Sniper's cache has a single data_access_time; writes into the L3 (fills,
  # writebacks from L2) are off the load critical path, so the read latency is
  # what matters for timing. memory3d's write energy is still used in the report.
  out = ['[perf_model/l3_cache]',
         'cache_size = %d   # KB simulated (%g slice(s) of %g MB = %g MB built)'
         % (size_kb, n, sim['slice_capacity_MB'], n * sim['slice_capacity_MB']),
         'data_access_time = %d   # %.3f ns read + %.3f ns wire at %g GHz'
         % (rd, sim['read_latency_ns'], extra_ns, args.core_ghz),
         'dvfs_domain = global   # global clock = perf_model/core/frequency']
  if args.llc_tags_cycles is not None:
    out.append('tags_access_time = %d' % args.llc_tags_cycles)
  # Some CPU configs (e.g. address_translation_schemes/*) use a 2-level private
  # hierarchy plus a shared NUCA cache as the LLC. Set it too; Sniper uses
  # whichever one the CPU config enables.
  bw = args.llc_bandwidth_gbps or peak_bandwidth_gbps(m3d, False) * n
  out += ['',
          '# Used only if the CPU config enables the NUCA cache.',
          '[perf_model/nuca]',
          'cache_size = %d   # KB' % size_kb,
          'data_access_time = %d   # cycles, global clock' % rd,
          'bandwidth = %s   # GB/s, memory3d peak read bandwidth x slices' % fmt(bw)]
  if args.llc_tags_cycles is not None:
    out.append('tags_access_time = %d' % args.llc_tags_cycles)
  if bw < 32:
    warn('memory3d peak bandwidth is only %.3g GB/s; the NUCA LLC will be bandwidth bound '
         '(override with --llc-bandwidth-gbps)' % bw)
  info = dict(open_row=False, bursts_per_line=max(1, int(math.ceil(LINE_BYTES / sim['access_bytes']))),
              bandwidth_gbps=bw, capacity_mb=n * sim['slice_capacity_MB'], simulated_capacity_mb=size_kb / 1024.,
              slices=n, area_mm2=area, wire_ns=extra_ns)
  return out, info


PRIVATE_CACHES = {'l1d': ('perf_model/l1_dcache', 'L1-D'), 'l2': ('perf_model/l2_cache', 'L2')}


def emit_private_cache_cfg(m3d, args):
  """The memory replaces a private per-core cache: one slice per core."""
  sim = m3d['simulator']
  section, _ = PRIVATE_CACHES[args.target]
  if not args.core_ghz:
    die('--target %s needs --core-ghz (caches are timed in core clock cycles)' % args.target)
  n = slices_in_area(sim, args.area_mm2) if args.area_mm2 else args.slices
  area = n * slice_mm2(sim)
  extra_ns = wire_ns(area, args)
  rd = int(math.ceil((sim['read_latency_ns'] + extra_ns) * args.core_ghz))
  size_kb = simulated_cache_kb(n, sim, args) if args.area_mm2 else int(sim['slice_capacity_MB'] * 1024 * n)
  sets = size_kb * 1024 // (LINE_BYTES * args.assoc)
  if not is_pow2(sets):
    warn('%d KB with %d ways gives %d sets, not a power of two' % (size_kb, args.assoc, sets))
  # Sniper's private caches have no bandwidth or bank model: only capacity and
  # read latency change. Writes (fills, stores) are off the load critical path.
  out = ['[%s]' % section,
         'cache_size = %d   # KB per core simulated (%g slice(s) of %g MB = %g MB built)'
         % (size_kb, n, sim['slice_capacity_MB'], n * sim['slice_capacity_MB']),
         'associativity = %d' % args.assoc,
         'data_access_time = %d   # %.3f ns read + %.3f ns wire at %g GHz'
         % (rd, sim['read_latency_ns'], extra_ns, args.core_ghz)]
  if args.llc_tags_cycles is not None:
    out.append('tags_access_time = %d' % args.llc_tags_cycles)
  info = dict(open_row=False, bursts_per_line=max(1, int(math.ceil(LINE_BYTES / sim['access_bytes']))),
              bandwidth_gbps=peak_bandwidth_gbps(m3d, False) * n,
              capacity_mb=n * sim['slice_capacity_MB'], simulated_capacity_mb=size_kb / 1024.,
              slices=n, area_mm2=area, wire_ns=extra_ns)
  return out, info


def memory3d_section(m3d, args, info, source):
  sim, dt = m3d['simulator'], m3d['dram_timing']
  e = dt['energy_pJ']
  instances = info['slices']
  port = slice_port(sim['design_name'], sim['access_bytes'])
  vals = dict(
    source=source,
    design=sim['design_name'],
    technology=sim['technology'],
    target=args.target,
    instances=instances,
    per_core='true' if args.target in PRIVATE_CACHES else 'false',
    open_row='true' if info['open_row'] else 'false',
    row_array='true' if m3d['dram_timing']['timing_ns'].get('tRCD') is not None else 'false',
    access_bytes=sim['access_bytes'],
    bursts_per_line=info['bursts_per_line'],
    gang=info.get('gang', 1),
    e_rd_pj=e['E_RD'], e_wr_pj=e['E_WR'], e_act_pj=e['E_ACT'], e_pre_pj=e['E_PRE'],
    leakage_mw=sim['leakage_power_mW'],
    refresh_mw=sim['refresh_power_mW'] or 0.0,
    slice_capacity_mb=sim['slice_capacity_MB'],
    slice_area_mm2=sim['slice_area_mm2'],
    port_links=port['links'],
    port_area_mm2=port['area_mm2'],
    port_pj_bit=port['pJ_bit'],
    stacked_layers=sim['stacked_layers'],
    read_latency_ns=sim['read_latency_ns'],
    write_latency_ns=sim['write_latency_ns'],
    peak_bandwidth_gbps=info['bandwidth_gbps'],
    capacity_mb=info['capacity_mb'],
    simulated_capacity_mb=info.get('simulated_capacity_mb', info['capacity_mb']),
    area_mm2=info['area_mm2'],
    wire_ns=info['wire_ns'],
    core_ghz=args.core_ghz or 0,
  )
  out = ['[memory3d]']
  for k, v in vals.items():
    if v is None:
      continue
    if isinstance(v, str):
      out.append('%s = "%s"' % (k, v))
    else:
      out.append('%s = %r' % (k, v))
  return out


def cmd_config(args):
  folder = resolve_memory3d_result(args)
  m3d = load_memory3d(folder)
  sim, t = m3d['simulator'], m3d['dram_timing']['timing_ns']
  if args.target == 'dram':
    body, info = emit_dram_cfg(m3d, args)
  elif args.target in PRIVATE_CACHES:
    body, info = emit_private_cache_cfg(m3d, args)
  else:
    body, info = emit_llc_cfg(m3d, args)
  header = [
    '# Generated by tools/memory3d_sniper.py from memory3d results in',
    '#   %s' % os.path.abspath(folder),
    '# Design %s: %s, %g MB/slice, %d banks, %d layer(s), %g mm^2/slice'
    % (sim['design_name'], sim['technology'], sim['slice_capacity_MB'], sim['banks_per_slice'],
       sim['stacked_layers'], sim['slice_area_mm2']),
    '# memory3d timing (ns): ' + ', '.join('%s=%.3f' % (k, v) for k, v in t.items() if v is not None),
    '# Not modeled by memory3d: %s. Not modeled by Sniper ddr: tRAS, tRRD, tFAW.'
    % ', '.join(m3d['dram_timing']['not_modeled']),
    '# Use together with a CPU config, e.g.  run-sniper -caddress_translation_schemes/baseline -c <this file> -- <app>',
    '',
  ]
  text = '\n'.join(header + body + [''] + memory3d_section(m3d, args, info, os.path.abspath(folder))) + '\n'
  out = args.output or os.path.join(os.path.dirname(os.path.abspath(folder)),
                                    'memory3d-%s.cfg' % args.target)
  with open(out, 'w') as fp:
    fp.write(text)
  print(out)
  return out


# ---------------------------------------------------------------------------
# Energy report from a Sniper run
# ---------------------------------------------------------------------------

def sniper_stats_dir(resultsdir):
  """run-sniper in this tree moves sim.* into <outputdir>/simulation/."""
  for d in (resultsdir, os.path.join(resultsdir, 'simulation')):
    if os.path.exists(os.path.join(d, 'sim.cfg')):
      return d
  die('no sim.cfg in %s or %s/simulation' % (resultsdir, resultsdir))


def load_sniper(resultsdir):
  resultsdir = sniper_stats_dir(resultsdir)
  sys.path.insert(0, os.path.join(SNIPER_ROOT, 'tools'))
  import sniper_lib
  res = sniper_lib.get_results(resultsdir=resultsdir)
  return res['config'], res['results']


def stat_sum(stats, key):
  v = stats.get(key, 0)
  return float(sum(v)) if isinstance(v, list) else float(v)


def stat_sum_re(stats, pattern):
  rx = re.compile(pattern)
  return sum(stat_sum(stats, k) for k in stats if rx.match(k))


def nuca_slices(config):
  """NUCA slices: one per tag directory, which sit at the DRAM controllers by default."""
  cores = int(config.get('general/total_cores', 1))
  where = config.get('perf_model/dram_directory/locations', 'dram').strip('"')
  if where != 'dram':
    warn('dram_directory/locations = %s; counting one NUCA slice per core' % where)
    return cores
  n = int(config.get('perf_model/dram/num_controllers', -1))
  if n > 0:
    return min(n, cores)
  step = int(config.get('perf_model/dram/controllers_interleaving', 0)) or cores
  return (cores + step - 1) // step


def memory3d_values(cfg_path):
  """The [memory3d] section of a generated .cfg, as Sniper config keys."""
  vals, section = {}, None
  with open(cfg_path) as fp:
    for line in fp:
      line = line.split('#', 1)[0].strip()
      if line.startswith('['):
        section = line.strip('[]')
      elif section == 'memory3d' and '=' in line:
        k, v = (x.strip() for x in line.split('=', 1))
        vals['memory3d/' + k] = v
  return vals


def energy_report(resultsdir, m3d_cfg=None):
  """m3d_cfg: a generated .cfg whose [memory3d] values replace the run's (energy
  constants and built slices), e.g. one regenerated with newer accounting."""
  config, stats = load_sniper(resultsdir)
  if m3d_cfg:
    config = dict(config, **memory3d_values(m3d_cfg))
  if 'memory3d/target' not in config:
    die('%s was not simulated with a memory3d-generated config' % resultsdir)
  c = lambda k, d=0.0: float(config.get('memory3d/' + k, d) or d)
  target = config['memory3d/target'].strip('"')
  open_row = config.get('memory3d/open_row', 'false').strip('"') == 'true'
  bursts = c('bursts_per_line', 1)                 # slice accesses per line
  gang = c('gang', 1)                              # dram: slices that open a row together
  access = c('access_bytes', LINE_BYTES)
  design = config.get('memory3d/design', '').strip('"')
  # Configs from before these keys: a row array has activation energy; the
  # port follows from the design (slice_port).
  row_array = (config['memory3d/row_array'].strip('"') == 'true' if 'memory3d/row_array' in config
               else c('e_act_pj') > 0)
  port_pj_bit = (c('port_pj_bit') if 'memory3d/port_pj_bit' in config
                 else slice_port(design, access)['pJ_bit'])
  port_mm2 = (c('port_area_mm2') if 'memory3d/port_area_mm2' in config
              else slice_port(design, access)['area_mm2'])
  instances = c('instances', 1)
  if config.get('memory3d/per_core', 'false').strip('"') == 'true':
    instances *= float(config.get('general/total_cores', 1))
  elif target == 'llc' and config.get('perf_model/nuca/enabled', 'false').strip('"') == 'true':
    instances *= nuca_slices(config)
  time_s = stats['global.time'] * 1e-15            # Sniper time is in fs

  counts, dyn = {}, {}
  if target == 'dram':
    counts['line_reads'] = stat_sum(stats, 'dram.reads')
    counts['line_writes'] = stat_sum(stats, 'dram.writes')
    if open_row:
      empty = stat_sum(stats, 'ddr.page-empty')
      miss = stat_sum(stats, 'ddr.page-miss')
      closing = stat_sum(stats, 'ddr.page-closing')
      counts['page_hits'] = stat_sum(stats, 'ddr.page-hits')
      counts['activations'] = empty + miss + closing
      counts['precharges'] = miss + closing
  else:
    freq = float(config.get('perf_model/core/frequency', 0))
    if c('core_ghz') and abs(freq - c('core_ghz')) > 1e-6:
      warn('config was generated for %g GHz but Sniper ran at %g GHz; cache cycles are off'
           % (c('core_ghz'), freq))
    types = r'(data|instruction|page_table_data|page_table_instruction)$'
    if target == 'l1d':
      # The core reads and writes one word per load or store. Fills write a
      # whole line and dirty evictions read one, so count those in words too.
      loads = stat_sum_re(stats, r'^L1-D\.loads-' + types)
      stores = stat_sum_re(stats, r'^L1-D\.stores-' + types)
      misses = stat_sum_re(stats, r'^L1-D\.(load|store)-misses-' + types)
      dirty = stat_sum(stats, 'L1-D.evict-M') + stat_sum(stats, 'L1-D.evict-O')
      counts['word_reads'] = loads + dirty * bursts
      counts['word_writes'] = stores + misses * bursts
    elif target == 'l2':
      # Reads are L1 misses; writes are L1 writebacks plus fills.
      counts['line_reads'] = stat_sum_re(stats, r'^L2\.loads-' + types)
      counts['line_writes'] = (stat_sum_re(stats, r'^L2\.stores-' + types)
                               + stat_sum_re(stats, r'^L2\.(load|store)-misses-' + types))
    elif config.get('perf_model/nuca/enabled', 'false').strip('"') == 'true':
      # NUCA LLC: reads from L2 misses, writes are L2 writebacks, plus fills.
      counts['line_reads'] = stat_sum(stats, 'nuca-cache.reads')
      counts['line_writes'] = (stat_sum(stats, 'nuca-cache.writes')
                               + stat_sum(stats, 'nuca-cache.read-misses')
                               + stat_sum(stats, 'nuca-cache.write-misses'))
    else:
      counts['line_reads'] = stat_sum_re(stats, r'^L3\.loads-' + types)
      counts['line_writes'] = (stat_sum_re(stats, r'^L3\.stores-' + types)
                               + stat_sum_re(stats, r'^L3\.(load|store)-misses-' + types))

  # Slice accesses: each moves one access-wide word through the slice's port.
  if target == 'l1d':
    rd, wr = counts['word_reads'], counts['word_writes']
  elif target == 'dram' and open_row:
    # A row opening reads (or writes) at least one whole word; lines past the
    # first word of an opening are charged per byte (whole words, as the
    # following lines of a streamed word come from the open row). A line is
    # one word of `bursts` ganged slices when the slice is narrower.
    per_word = access * bursts / LINE_BYTES          # lines per (ganged) word
    reads, writes = counts['line_reads'], counts['line_writes']
    share = reads / (reads + writes) if reads + writes else 0.0
    words = lambda lines, opens: opens + max(0.0, lines - opens * per_word) / per_word
    rd = words(reads, counts['activations'] * share) * bursts
    wr = words(writes, counts['activations'] * (1 - share)) * bursts
  else:
    # Caches and atomic memories: no row buffer, so every line reads its words.
    rd, wr = counts['line_reads'] * bursts, counts['line_writes'] * bursts
  counts['slice_reads'], counts['slice_writes'] = rd, wr
  dyn['read_J'] = rd * c('e_rd_pj') * 1e-12
  dyn['write_J'] = wr * c('e_wr_pj') * 1e-12
  if open_row and target == 'dram':
    dyn['activate_J'] = counts['activations'] * gang * c('e_act_pj') * 1e-12
    dyn['precharge_J'] = counts['precharges'] * gang * c('e_pre_pj') * 1e-12
  elif row_array:
    # A cache built from a row array opens and closes a row on every access.
    dyn['activate_J'] = (rd + wr) * c('e_act_pj') * 1e-12
    dyn['precharge_J'] = (rd + wr) * c('e_pre_pj') * 1e-12
  dyn['port_J'] = (rd + wr) * 8 * access * port_pj_bit * 1e-12
  static = {
    'leakage_J': c('leakage_mw') * 1e-3 * instances * time_s,
    'refresh_J': c('refresh_mw') * 1e-3 * instances * time_s,
  }
  dynamic_J = sum(dyn.values())
  static_J = sum(static.values())
  total = dynamic_J + static_J
  instr = stat_sum(stats, 'performance_model.instruction_count')
  report = {
    'resultsdir': os.path.abspath(resultsdir),
    'design': config.get('memory3d/design', '').strip('"'),
    'technology': config.get('memory3d/technology', '').strip('"'),
    'target': target,
    'instances': instances,
    'sim_time_s': time_s,
    'instructions': instr,
    'ipc_per_core': stats.get('ipc'),
    'counts': counts,
    'dynamic_energy_J': dyn,
    'static_energy_J': static,
    'memory_energy_J': total,
    'memory_avg_power_W': total / time_s if time_s else None,
    'memory_energy_per_instruction_pJ': total / instr * 1e12 if instr else None,
    'memory_area_mm2': (c('slice_area_mm2') + port_mm2) * instances,
    'port_area_mm2': port_mm2 * instances,
    'port_pJ_bit': port_pj_bit,
  }
  if target == 'dram':
    lat = stat_sum(stats, 'dram.total-access-latency')
    n = stat_sum(stats, 'dram.total-accesses-data') + stat_sum(stats, 'dram.total-accesses-metadata')
    report['avg_dram_access_latency_ns'] = lat * 1e-6 / n if n else None
  return report


def print_report(r):
  print('memory3d x Sniper report: %s (%s) as %s, %d instance(s)'
        % (r['design'], r['technology'], r['target'], r['instances']))
  print('  simulated time        %.6g s, %d instructions' % (r['sim_time_s'], r['instructions']))
  if r['ipc_per_core']:
    print('  IPC per core          ' + ' '.join('%.3f' % x for x in r['ipc_per_core']))
  if r.get('avg_dram_access_latency_ns') is not None:
    print('  avg DRAM latency      %.2f ns (Sniper ddr model)' % r['avg_dram_access_latency_ns'])
  for k, v in r['counts'].items():
    print('  %-21s %d' % (k, v))
  for k, v in list(r['dynamic_energy_J'].items()) + list(r['static_energy_J'].items()):
    print('  %-21s %.6g J' % (k, v))
  print('  memory energy         %.6g J' % r['memory_energy_J'])
  if r['memory_avg_power_W'] is not None:
    print('  memory avg power      %.6g W' % r['memory_avg_power_W'])
  if r['memory_energy_per_instruction_pJ'] is not None:
    print('  memory energy/instr   %.4g pJ' % r['memory_energy_per_instruction_pJ'])
  print('  memory area           %.4g mm^2' % r['memory_area_mm2'])


def cmd_energy(args):
  r = energy_report(args.resultsdir, args.m3d_cfg)
  out = os.path.join(args.resultsdir, 'memory3d-energy.json')
  with open(out, 'w') as fp:
    json.dump(r, fp, indent=2)
  if args.json:
    print(json.dumps(r, indent=2))
  else:
    print_report(r)
    print('  (written to %s)' % out)


def cmd_run(args):
  if not args.sniper_args:
    die('give the run-sniper arguments after "--", e.g. -- -n 1 -caddress_translation_schemes/baseline -- ./app')
  sargs = list(args.sniper_args)
  if not os.path.isdir(args.design):
    base = os.path.join(args.workdir, '%s-%s' % (utc_stamp(), os.path.splitext(os.path.basename(args.design))[0]))
    args.memory3d_output = os.path.join(base, 'memory3d')
  else:
    base = os.path.join(args.workdir, '%s-%s' % (utc_stamp(), os.path.basename(os.path.normpath(args.design))))
  os.makedirs(base, exist_ok=True)
  args.output = args.output or os.path.join(base, 'memory3d-%s.cfg' % args.target)
  cfg = cmd_config(args)
  simdir = os.path.join(base, 'sniper')
  # The memory3d config goes last before the app so it overrides the CPU config.
  if '--' in sargs:
    i = sargs.index('--')
    sargs = sargs[:i] + ['-c', cfg] + sargs[i:]
  else:
    sargs = sargs + ['-c', cfg]
  cmd = [os.path.join(SNIPER_ROOT, 'run-sniper'), '-d', simdir] + sargs
  print('[sniper] ' + ' '.join(shlex.quote(c) for c in cmd), file=sys.stderr)
  rc = subprocess.call(cmd)
  if rc != 0:
    die('run-sniper exited with %d' % rc)
  args.resultsdir = simdir
  cmd_energy(args)


# ---------------------------------------------------------------------------

def add_config_args(p):
  p.add_argument('design', help='memory3d design YAML, or an existing memory3d run folder')
  p.add_argument('--target', choices=('dram', 'llc', 'l2', 'l1d'), default='dram',
                 help='replace main memory (dram, default), the last-level cache (llc), '
                      'or each core\'s private L2 (l2) or L1 data cache (l1d)')
  p.add_argument('-o', '--output', help='output .cfg path')
  p.add_argument('--channels', type=int, default=1,
                 help='dram: independent memory3d slices, one per channel (power of 2)')
  p.add_argument('--slices', type=float, default=1,
                 help='caches: memory3d slices that make up one cache (per core for l1d/l2)')
  p.add_argument('--capacity-gb', type=float,
                 help='dram, iso-capacity: build this capacity from slices, spread evenly over '
                      '--channels (overrides one slice per channel)')
  p.add_argument('--footprint-mm2', type=float,
                 help='dram, iso-footprint: as many slices as fit in this area, spread evenly over '
                      '--channels; capacity follows (overrides --capacity-gb)')
  p.add_argument('--area-mm2', type=float,
                 help='caches, iso-area: as many slices as fit in this area (per core for l1d/l2); '
                      'overrides --slices')
  p.add_argument('--max-cache-mb', type=float, default=2048,
                 help='caches with --area-mm2: cap on the simulated capacity, per cache (default 2048)')
  p.add_argument('--wire-ns-per-mm', type=float, default=0.0,
                 help='round-trip wire delay to tiled slices, ns per mm of the tiled square\'s side '
                      '(added to cache latency or dram controller delay; default 0)')
  p.add_argument('--core-ghz', type=float, help='caches: core clock used to convert ns to cycles')
  p.add_argument('--assoc', type=int, default=16, help='l1d/l2: associativity (default 16)')
  p.add_argument('--llc-tags-cycles', type=int, help='caches: override tags_access_time')
  p.add_argument('--llc-bandwidth-gbps', type=float,
                 help='llc: NUCA data bandwidth (default: memory3d peak read bandwidth x slices)')
  p.add_argument('--controller-delay-ns', type=float, default=0.0,
                 help='dram: memory controller + PHY delay, not modeled by memory3d (default 0)')
  p.add_argument('--bank-keep-open-ns', type=float, default=60000.0,
                 help='dram, open-row memories: idle time before a row is closed')
  p.add_argument('--refresh-interval-ns', type=float, default=0.0,
                 help='dram: refresh period for Sniper refresh stalls (default 0 = off; '
                      'memory3d does not model tREFI)')
  p.add_argument('--refresh-length-ns', type=float, default=0.0,
                 help='dram: refresh busy time per interval (memory3d does not model tRFC)')
  p.add_argument('--data-activity', type=float, help='passed to memory3d run')
  p.add_argument('--memory3d', default=DEFAULT_MEMORY3D, help='memory3d checkout')
  p.add_argument('--memory3d-python', help='Python with memory3d installed')
  p.add_argument('--memory3d-output', help='folder for the memory3d run (must be new)')
  p.add_argument('--workdir', default=os.path.join(os.getcwd(), 'memory3d-sniper-runs'),
                 help='where new run folders are created (YYYYMMDD-HHMMSSZ-<design>)')


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  sub = ap.add_subparsers(dest='cmd', required=True)
  p = sub.add_parser('config', help='make a Sniper config from a memory3d design')
  add_config_args(p)
  p.set_defaults(func=cmd_config)
  p = sub.add_parser('energy', help='memory energy/power report for a Sniper run')
  p.add_argument('resultsdir')
  p.add_argument('--json', action='store_true')
  p.add_argument('--m3d-cfg', help='generated .cfg whose [memory3d] values replace the run\'s')
  p.set_defaults(func=cmd_energy)
  p = sub.add_parser('run', help='memory3d -> config -> run-sniper -> energy',
                     usage='%(prog)s design [options] -- <run-sniper args> -- <app>')
  add_config_args(p)
  p.add_argument('--json', action='store_true')
  p.set_defaults(func=cmd_run)
  # `run` passes everything after the first "--" to run-sniper untouched.
  argv, sniper_args = sys.argv[1:], []
  if argv and argv[0] == 'run' and '--' in argv:
    i = argv.index('--')
    argv, sniper_args = argv[:i], argv[i + 1:]
  args = ap.parse_args(argv)
  args.sniper_args = sniper_args
  args.func(args)


if __name__ == '__main__':
  main()
