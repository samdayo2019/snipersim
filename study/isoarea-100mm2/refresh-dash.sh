#!/bin/bash
# Regenerate the dashboard CSVs from finished runs into dash/.
R=/nfs/pool0/sadayo24/snipersim-l3fix/study/isoarea-100mm2
source /nfs/pool0/sadayo24/snipersim-l3fix/el8/env.sh
cd $R && python3 peek.py --csv-dir dash
