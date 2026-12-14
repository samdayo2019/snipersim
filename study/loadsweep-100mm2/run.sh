#!/bin/bash
# Load sweep: N = 8..64 copies of codex_sandbox on an N-core mesh CPU, 100 mm^2 of stacked memory
# (8 controllers, as the isoarea mixes) vs DDR5 with 1 controller (76.8 GB/s) and 8 (614 GB/s, server-class).
# Every config gets the same 1 MB NUCA slice per tile. Pinned to 16 host cores (HOSTCPUS).
# Usage: run.sh plan|run|collect [extra memory3d_sweep.py args]
B=/nfs/pool0/sadayo24/snipersim-l3fix
R=/nfs/pool0/sadayo24/snipersim-l3fix/study/loadsweep-100mm2
source $B/el8/env.sh
CMD=$1; shift
HOSTCPUS=${HOSTCPUS:-96-111}
BASE="-caddress_translation_schemes/baseline -c dram_configs/ddr5_4800 -c scheduler/type=pinned -c prefetcher"
BASE+=" -c network/memory_model_1=emesh_hop_by_hop -c perf_model/nuca/cache_size=1024"
# Sniper counts host cores only among CPUs 0-83 (loops to the _SC_NPROCESSORS_ONLN constant), so under
# taskset 96-111 it finds 0 and the barrier never releases: set num_host_cores explicitly.
BASE+=" -c general/num_host_cores=8"
# EXTRA: more CPU config, e.g. the mesh shape for N=32 (Sniper builds only square-ish meshes itself):
#   EXTRA="-c network/emesh_hop_by_hop/size=8:4" ./run.sh run --only-workloads codex_n32
BASE+=" ${EXTRA:-}"
PATH1="-c perf_model/dram/num_controllers=8 -c perf_model/dram/ddr/num_channels=1"
PATH1+=" -c perf_model/dram/ddr/open_page/channel_bits=0 -c perf_model/nuca/cache_size=1024"
OUT=(); [ "$CMD" = collect ] && OUT=(-o $R/results-loads.csv)
exec taskset -c $HOSTCPUS python3 $B/tools/memory3d_sweep.py $CMD --root $R --placements dram \
  --baselines baseline ddr5x8 --designs $(cat $R/designs.txt) \
  --footprint-mm2 100 --channels 8 --controller-delay-ns 5 --local-dir /dev/shm/m3d-load --stop-after-roi \
  --workloads $R/loads.tsv --cpu-config="$BASE" --post-config="$PATH1" "${OUT[@]}" "$@"
