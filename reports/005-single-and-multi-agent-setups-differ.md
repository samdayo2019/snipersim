# The single-agent and multi-agent runs differ in more than the agent count

Problem. The single-trace runs have an 8 MB local L3, one controller and no mesh; the multi-core
runs have a 1 MB NUCA slice a tile, 8 controllers and a mesh. A change from 1 to 8 agents mixes
all of these.

Where. study/isoarea-100mm2/run.sh (traces part) against loadsweep-100mm2/run.sh.

Evidence. The two run.sh files' --cpu-config and --post-config.

Failing case. Reading the 1-agent to 8-agent rise in bandwidth or fall in IPC as an effect of
load alone.

Effect on the readings. The single-agent line of AGENTS.md is not on the same chip as the load
sweep's rows.

Fix. A single-agent reference on the load sweep's chip: the 8-tile mesh with one core running
(docs/plan P0.8).
