#!/bin/bash
# Runs the reference set 9 more times (multi-core part; s01 also the single-core part), after the
# saved run 'current', so refcheck.py --spread has 10 runs. One run at a time on CPUs 96-111.
D=/nfs/pool0/sadayo24/snipersim-l3fix/study/refset
for i in 01 02 03 04 05 06 07 08 09; do
  if [ $i = 01 ]; then $D/run.sh run s$i; else PART=loads $D/run.sh run s$i; fi
done
echo SPREAD-RUNS-DONE
