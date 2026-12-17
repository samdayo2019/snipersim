#!/bin/bash
# Iso-area main memory: memory3d memory stacked over the CPU, 100 mm^2 (the CPU footprint),
# 15 technology points (designs.txt), agentic CPU traces.
# Runs pinned to the host's 16 CPUs (docs/machine; CPUS, default 128-143 on rsgvm20).
# Usage: run.sh plan|run|collect [extra memory3d_sweep.py args, e.g. --parallel 48]
B=/nfs/pool0/sadayo24/snipersim-l3fix
R=/nfs/pool0/sadayo24/snipersim-l3fix/study/isoarea-100mm2
W=/nfs/pool0/sadayo24/sniper-workloads/agentic
source $B/el8/env.sh
CMD=$1; shift
COMMON=(--root $R --placements dram --baselines baseline --designs $(cat $R/designs.txt)
        --footprint-mm2 100 --channels 8 --controller-delay-ns 5
        --local-dir /dev/shm/m3d-el8 --stop-after-roi)
BASE="-caddress_translation_schemes/baseline -c dram_configs/ddr5_4800 -c scheduler/type=pinned -c prefetcher"
BASE+=" -c general/num_host_cores=16"
PIN="taskset -c ${CPUS:-128-143}"
PATH1="-c perf_model/dram/num_controllers=8 -c perf_model/dram/ddr/num_channels=1"
PATH1+=" -c perf_model/dram/ddr/open_page/channel_bits=0 -c perf_model/nuca/cache_size=1024"

# 1) 23 single-core traces: one core, one controller with 8 channels (as the earlier agentic sweep).
#    PART=traces or PART=mixes runs only one part (e.g. both at once, in two processes).
OUT1=(); [ "$CMD" = collect ] && OUT1=(-o $R/results-traces.csv)
[ "$PART" != mixes ] && $PIN python3 $B/tools/memory3d_sweep.py $CMD "${COMMON[@]}" --workloads $W/workloads.tsv \
  --cpu-config="$BASE" "${OUT1[@]}" "$@"

# 2) 4 eight-core mixes: a controller and a 1 MB NUCA slice per tile, the memory over each core
#    (as agentic-path1-v2). The DDR5 baseline keeps its one controller.
OUT2=(); [ "$CMD" = collect ] && OUT2=(-o $R/results-mixes.csv)
[ "$PART" != traces ] && $PIN python3 $B/tools/memory3d_sweep.py $CMD "${COMMON[@]}" --workloads $W/mixes.tsv \
  --cpu-config="$BASE -c network/memory_model_1=emesh_hop_by_hop" --post-config="$PATH1" "${OUT2[@]}" "$@"
