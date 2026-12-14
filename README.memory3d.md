# memory3d + Sniper

[memory3d](repos/memory3d) models one planar or 3D-stacked memory (SRAM,
DRAM, RRAM, gain cell) at circuit level: area, latency, energy, leakage and
bank throughput. Sniper simulates the CPU system around it. The bridge
`tools/memory3d_sniper.py` turns a memory3d result into a Sniper
configuration and turns a Sniper run back into memory energy and power.

```
design.yaml --memory3d run--> dram-timing.json, simulator.json, throughput.json
            --memory3d_sniper.py config--> memory3d-<target>.cfg
            --run-sniper -c <cpu> -c memory3d-<target>.cfg--> Sniper results
            --memory3d_sniper.py energy--> memory3d-energy.json (energy, power, area)
```

## Setup

```console
# Sniper (once). If bzip2/Boost/SQLite headers are missing and you have no root,
# unpack the -dev packages locally and point the build at them:
#   apt-get download libbz2-dev libsqlite3-dev libboost1.83-dev
#   for f in *.deb; do dpkg -x $f $DEPS; done
#   export CPATH=$DEPS/usr/include LIBRARY_PATH=$DEPS/usr/lib/x86_64-linux-gnu BOOST_INCLUDE=$DEPS/usr/include
make -j

# memory3d (once): tools/memory3d_sniper.py looks for repos/memory3d/.venv
cd repos/memory3d && python3 -m venv .venv && .venv/bin/pip install -e . && cd -
```

Use `--memory3d-python` or `MEMORY3D_PYTHON` to use another environment.

## One-step run

```console
tools/memory3d_sniper.py run repos/memory3d/examples/smoke/hbm-stacked-dram.yaml \
    --channels 8 -- -n 4 --roi -caddress_translation_schemes/baseline -- ./my_app args
```

This makes `memory3d-sniper-runs/YYYYMMDD-HHMMSSZ-<design>/` with
`memory3d/` (the memory3d run), `memory3d-dram.cfg`, `sniper/` (the Sniper
output) and `sniper/memory3d-energy.json`. The memory3d config is added
after your own `-c` options, so it overrides the CPU config's memory.
In this fork every run needs one of the `address_translation_schemes/*`
configs, which provide the MimicOS settings. Plain `-c gainestown` stops with
a missing `general/enable_userspace_mimicos` error.

## Step by step

```console
tools/memory3d_sniper.py config design.yaml -o mem.cfg            # or a memory3d run folder
./run-sniper -n 4 -d out -caddress_translation_schemes/baseline -c mem.cfg -- ./my_app
tools/memory3d_sniper.py energy out
```

For a sweep, run `memory3d explore`/`sweep`, then `config` on each run
folder. Sweep run folders have no `throughput.json`, so the bandwidth is read
from `result.json` (`metrics.throughput`). Compare against a baseline such as
`-c dram_configs/ddr5_4800`.

## Targets

**`--target dram` (default): the memory is main memory.** It uses Sniper's
detailed `ddr` model. One memory3d memory is one slice; `--channels N` puts
N independent slices behind one controller, one per channel.

A memory3d memory has a single word-wide port. So model a multi-channel
device by its channel, not by the whole device. For HBM4, use
`examples/real_memories/hbm4-pseudo-channel.yaml` with `--channels 64`, which
gives 32 GiB. The whole-stack `hbm4.yaml` puts all 2048 banks behind one
32-byte port, which gives about 3.6 GB/s.

| Sniper `perf_model/dram/ddr` | memory3d source |
|---|---|
| `bank_open_delay` | tRCD |
| `access_cost` / `write_access_cost` | tCL / tWR (row hit) |
| `bank_close_delay` | tRP on a row conflict |
| `num_banks`, `dram_page_size` | `banks_per_slice`, `page_size_bytes` / 64 |
| `data_bus_width` x `dram_speed` | word width and peak bandwidth from `throughput.json` |
| `intercommand_delay*` | tCCD per 64-byte line (one access per word) |

Memories without a row buffer (SRAM, RRAM, gain cell) use tAA per access,
and their bank stays busy for tRC minus tAA. Writes use memory3d's write
latency, so slow non-volatile writes occupy the bank longer.

**`--target llc`: the memory is the last-level cache**, for stacked SRAM
such as V-cache. It sets the size and `data_access_time` of both
`perf_model/l3_cache` and `perf_model/nuca`. Sniper uses whichever one the CPU
config enables. For example, `gainestown` has an L3, while
`address_translation_schemes/*` use a NUCA LLC. The NUCA cache also gets
memory3d's peak bandwidth; `--llc-bandwidth-gbps` overrides it.

Pass `--core-ghz` with the frequency the simulation really runs at, because
Sniper times caches in cycles. A later `-c` can change it: for example,
`address_translation_schemes/baseline` sets a 5.1 GHz Meteor Lake core over
`gainestown`. The energy step warns when the two frequencies differ.
Associativity and tag time come from your CPU config, or use
`--llc-tags-cycles`.

## Sweeps

`tools/memory3d_sweep.py` runs every memory3d run folder under
`memory_design_sweeps/<sweep>/memory3d/<variant>/runs/` at every placement
(`dram`, `llc`, `l2`, `l1d`) on every workload in a TSV list, plus one baseline
per workload.

```console
tools/memory3d_sweep.py plan                    # count the jobs
tools/memory3d_sweep.py run --parallel 64       # resumable; failed runs are retried twice
tools/memory3d_sweep.py collect                 # -> memory_design_sweeps/results.csv
```

Results go to `<sweep>/sniper/<placement>/<variant>/<design>/<workload>/` and
`baseline/<workload>/`. Each job simulates the same window: 50M instructions
of cache warmup from the start of the workload's ROI, then 100M detailed.
`speedup_vs_baseline` in the CSV is a ratio of instructions per simulated
second. The default system is 8 cores running 4-thread workloads, so no
thread shares a core. Sniper's pinned scheduler can deadlock when runnable
threads outnumber cores.

## Energy report

`energy` reads the `[memory3d]` section that the generated config left in
`sim.cfg`, so it needs only the Sniper output folder.

- **Dynamic.** Reads and writes cost E_RD and E_WR per memory word. A 64-byte
  line is `ceil(64 / word bytes)` words. Open-row memories add E_ACT per
  activation and E_PRE per conflict precharge, from Sniper's row-buffer stats.
  For the LLC, writes are L2 writebacks plus fills.
- **Static.** Leakage plus refresh power of every slice, over the simulated
  time.
- **Area.** The slice footprint times the slice count.

memory3d's operation energy already includes the external vertical link, so
the report does not add it again.

## Changes to Sniper's `ddr` model

- **Row hits fixed.** An in-order request used to overwrite the bank's open
  row with its own row before the row-hit check. So almost every access was a
  row hit, and tRCD and tRP had no effect. The check now sees the row that is
  really open. This also changes results for the stock `dram_configs/ddr*`
  files, which now show realistic row-miss rates.
- **Closed-row policy fixed.** It now leaves no row open. Before, it left row
  0 "open", so requests to row 0 could hit.
- Timing values now keep picosecond resolution. Before, they were truncated
  to whole nanoseconds, which zeroed sub-ns tRP or tCCD values.
- Bus bandwidth may be fractional (bits/ns).
- A data transfer shorter than 1 ns no longer divides by zero.
- The new optional key `write_access_cost` sets the column write time. It
  defaults to `access_cost`, so existing configs behave as before.

## Other Sniper changes

- Trace threads are no longer pinned to host CPUs unless
  `SNIPER_PIN_TRACE_THREADS=1`. The pinning put every trace thread of every
  simulation on host CPU 0, so parallel simulations ran about 10x slower.
- A trace thread that the scheduler has taken off its core now waits for a
  core instead of asserting ("We cannot execute instructions while not on a
  core").

## Limits

- memory3d does not model tREFI, tRFC, tFAW, tRTP, tWTR or tCWL. Refresh
  stalls are off by default. Set `--refresh-interval-ns` and
  `--refresh-length-ns` to add them. Refresh power is always counted.
- Sniper's `ddr` model does not enforce tRAS, tRRD or tFAW.
- memory3d does not model a memory controller or PHY.
  `--controller-delay-ns` (default 0) adds one. Match it to your baseline for a
  fair comparison: `ddr5_4800` uses 15 ns.
- memory3d times one access to the far corner, not the average address.
- The classic Sniper L3 has no bank or bandwidth model, so there the LLC
  target changes only capacity and latency. The NUCA LLC also models
  bandwidth.
