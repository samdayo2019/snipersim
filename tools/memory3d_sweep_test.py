#!/usr/bin/env python3
"""Checks memory3d_sweep.verdict, which decides a run's status, on made-up runs (docs/changelog RUN STATUS).

  python3 tools/memory3d_sweep_test.py      prints each case; exit 1 on a mismatch
"""

import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from memory3d_sweep import verdict  # noqa: E402

HEAD = '[ROI-ICOUNT] Detailed region of 1000 instructions\n[SNIPER] Enabling performance models\n'
LEAVE = '[SNIPER] Leaving ROI after 1.00 seconds\n'
SIM = '[SNIPER] Simulated 0.0M instructions, 0.0M cycles, 1.00 IPC\n'
SEGV = '[SNIPER] ERROR: Process killed by SIGSEGV (signal 11)\n'


def make_db(path, prefixes, begin=0, end=1000):
  """A stats database shaped like Sniper's, with instruction counts at roi-begin and roi-end."""
  con = sqlite3.connect(path)
  con.execute('CREATE TABLE names (nameid INTEGER, objectname TEXT, metricname TEXT)')
  con.execute('CREATE TABLE prefixes (prefixid INTEGER, prefixname TEXT)')
  con.execute('CREATE TABLE `values` (prefixid INTEGER, nameid INTEGER, core INTEGER, value INTEGER)')
  con.execute("INSERT INTO names VALUES (7, 'performance_model', 'instruction_count')")
  for i, p in enumerate(prefixes, 1):
    con.execute('INSERT INTO prefixes VALUES (?, ?)', (i, p))
    n = {'roi-begin': begin, 'roi-end': end}.get(p, 0)
    if n:                                    # Sniper writes only non-zero values
      con.execute('INSERT INTO `values` VALUES (?, 7, 0, ?)', (i, n))
  con.commit()
  con.close()


def main():
  d = tempfile.mkdtemp()
  full = os.path.join(d, 'full.db')
  make_db(full, ['start', 'roi-begin', 'roi-end'])
  short = os.path.join(d, 'short.db')
  make_db(short, ['start', 'roi-begin', 'roi-end'], begin=100, end=400)
  noend = os.path.join(d, 'noend.db')
  make_db(noend, ['start', 'roi-begin'])
  corrupt = os.path.join(d, 'corrupt.db')
  with open(corrupt, 'wb') as fp:
    fp.write(b'not a database' * 100)
  missing = os.path.join(d, 'missing.db')
  cases = [
    ('clean', HEAD + LEAVE + SIM, full, 0, dict(status='ok', window_asked=1000, window_measured=1000)),
    ('abort before the ROI end', HEAD + '*ERROR* assertion\n' + LEAVE + SIM, full, 0, dict(status='aborted')),
    ('Leaving ROI without Simulated', HEAD + LEAVE, full, 'stopped', dict(status='aborted')),
    ('no roi-end in the database', HEAD + LEAVE + SIM, noend, 0, dict(status='aborted')),
    ('database missing', HEAD + LEAVE + SIM, missing, 0, dict(status='aborted')),
    ('database corrupt', HEAD + LEAVE + SIM, corrupt, 0, dict(status='aborted')),
    ('crash before the ROI end, non-zero exit', HEAD + SEGV, missing, 139, dict(status='sniper-failed')),
    ('timeout before the ROI end', HEAD, missing, 'timeout', dict(status='timeout')),
    ('ROI closed at shutdown, short window', HEAD + '[TRACE:0] -- DONE --\n' + LEAVE + SIM, short, 0,
     dict(status='ok', window_asked=1000, window_measured=300)),
    ('fault after the ROI end', HEAD + LEAVE + SIM + SEGV, full, 139,
     dict(status='ok', after_roi_exit=139, after_roi_fault='[SNIPER] ERROR: Process killed',
          window_asked=1000, window_measured=1000)),
  ]
  bad = 0
  for name, log, db, rc, want in cases:
    got = verdict(log, db, rc)
    ok = got == want
    bad += not ok
    print('%-42s %s%s' % (name, 'pass' if ok else 'FAIL', '' if ok else '  got %s, want %s' % (got, want)))
  if os.path.exists(missing):
    print('verdict created the missing database: FAIL')
    bad += 1
  sys.exit(1 if bad else 0)


if __name__ == '__main__':
  main()
