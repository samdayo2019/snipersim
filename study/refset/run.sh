#!/bin/bash
# Reference set (docs/running REFERENCE SET): short jobs rerun after every change and
# compared with saved/ by refcheck.py. One job at a time on the host's 16 CPUs (docs/machine, reports/007).
# Usage: run.sh plan|run|collect [RUN]   RUN names the copy under runs/ (default: current).
#        PART=traces|loads limits it to one part; ONLY="codex_n64_ref" to some workloads.
B=/nfs/pool0/sadayo24/snipersim-l3fix
D=$B/study/refset
I=$B/study/isoarea-100mm2
source $B/el8/env.sh
CMD=$1; RUN=${2:-current}
R=$D/runs/$RUN
mkdir -p $R/20261024-link-frontier
[ -e $R/20261024-link-frontier/memory3d ] || ln -s $I/20261024-link-frontier/memory3d $R/20261024-link-frontier/memory3d
DESIGN=tsv_16384k_ea9b4d7e_h_tree_bottom
ONLYW=(); [ -n "$ONLY" ] && ONLYW=(--only-workloads $ONLY)
COMMON=(--root $R --placements dram --designs $DESIGN --footprint-mm2 100 --channels 8
        --controller-delay-ns 5 --local-dir /dev/shm/m3d-ref --stop-after-roi --parallel 1
        --retries 0 "${ONLYW[@]}")
BASE="-caddress_translation_schemes/baseline -c dram_configs/ddr5_4800 -c scheduler/type=pinned -c prefetcher"
BASE+=" -c general/num_host_cores=16"
PATH1="-c perf_model/dram/num_controllers=8 -c perf_model/dram/ddr/num_channels=1"
PATH1+=" -c perf_model/dram/ddr/open_page/channel_bits=0 -c perf_model/nuca/cache_size=1024"
PIN="taskset -c ${CPUS:-96-111}"  # CPUS: the host's range (docs/machine)

# traces: the iso-area single-core setup (isoarea-100mm2/run.sh part 1), DDR5 with 1 controller.
if [ "$PART" != loads ]; then $PIN python3 $B/tools/memory3d_sweep.py $CMD "${COMMON[@]}" \
  --baselines baseline --workloads $D/traces.tsv --cpu-config="$BASE" \
  $( [ "$CMD" = collect ] && echo "-o $R/results-traces.csv" ) || exit 1
fi

# loads: the load sweep setup (loadsweep-100mm2/run.sh), DDR5 with 8 controllers.
if [ "$PART" != traces ]; then $PIN python3 $B/tools/memory3d_sweep.py $CMD "${COMMON[@]}" \
  --baselines ddr5x8 --workloads $D/loads.tsv \
  --cpu-config="$BASE -c network/memory_model_1=emesh_hop_by_hop -c perf_model/nuca/cache_size=1024" \
  --post-config="$PATH1" $( [ "$CMD" = collect ] && echo "-o $R/results-loads.csv" ) || exit 1
fi
