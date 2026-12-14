#!/bin/bash
# Rerun the 4 mix DDR5 baselines to match the stacked mix runs: 1 MB NUCA slice per tile (was the
# default 8 MB/core) and refresh off (the stacked runs have none; the old mix8_long baseline crashed
# once refresh fired). Old results: baseline-mixes-old-l3-8MB/. Pinned to the load sweep's 16 host cores.
B=/nfs/pool0/sadayo24/snipersim-l3fix
R=/nfs/pool0/sadayo24/snipersim-l3fix/study/isoarea-100mm2
W=/nfs/pool0/sadayo24/sniper-workloads/agentic
source $B/el8/env.sh
BASE="-caddress_translation_schemes/baseline -c dram_configs/ddr5_4800 -c scheduler/type=pinned -c prefetcher"
BASE+=" -c network/memory_model_1=emesh_hop_by_hop -c perf_model/nuca/cache_size=1024 -c perf_model/dram/ddr/refresh_interval=0"
# Sniper counts host cores only among CPUs 0-83 (loops to the _SC_NPROCESSORS_ONLN constant), so under
# taskset 96-111 it finds 0 and the barrier never releases: set num_host_cores explicitly.
BASE+=" -c general/num_host_cores=8"
exec taskset -c ${HOSTCPUS:-96-111} python3 $B/tools/memory3d_sweep.py run --root $R --placements dram --baselines baseline \
  --designs NO_DESIGNS --footprint-mm2 100 --channels 8 --controller-delay-ns 5 \
  --local-dir /dev/shm/m3d-el8 --stop-after-roi --workloads $W/mixes.tsv --cpu-config="$BASE" "$@"
