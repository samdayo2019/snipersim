# Source before running Sniper or the memory3d tools from this tree on Rocky 8 hosts (e.g. rsgvm19).
# python3 -> 3.12 (system python3 is 3.6); memory3d venv packages (yaml, memory3d) on PYTHONPATH.
B=/nfs/pool0/sadayo24/snipersim-l3fix
export PATH=$B/el8/bin:$PATH
export PYTHONPATH=$B/repos/memory3d/src:$B/repos/memory3d/.venv/lib/python3.12/site-packages${PYTHONPATH:+:$PYTHONPATH}
export LD_LIBRARY_PATH=$B/libtorch/lib:$B/xed_kit/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
export MEMORY3D_PYTHON=$B/el8/bin/python3
