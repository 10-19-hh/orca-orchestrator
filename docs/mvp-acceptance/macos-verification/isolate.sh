#!/bin/sh
# Usage: isolate.sh WORKTREE SCRATCH LABEL PYTHON
# Re-runs only the store test modules that failed in the full runs, with another interpreter,
# to separate the SQLite library from the product code. Same env -i, no ORCA_*.
set -u
WT=$1 S=$2 LABEL=$3 PY=$4
LOGS=$S/logs
tmp=$S/tmp-$LABEL
mkdir -p "$tmp"
cd "$WT" || exit 1
{
  echo "label=$LABEL"
  env -i HOME="$HOME" PATH=/usr/bin:/bin LANG=en_US.UTF-8 TMPDIR="$tmp" PYTHONPATH=src:tests \
    "$PY" -c 'import sys,sqlite3,_sqlite3,orca_orchestrator;print("python="+sys.version.split()[0]);print("sqlite="+sqlite3.sqlite_version);print("_sqlite3="+_sqlite3.__file__);print("orca_orchestrator="+orca_orchestrator.__file__)'
} > "$LOGS/$LABEL.meta" 2>&1
t0=$(date +%s)
env -i HOME="$HOME" PATH=/usr/bin:/bin LANG=en_US.UTF-8 TMPDIR="$tmp" PYTHONPATH=src:tests \
  "$PY" -m unittest -v test_loop_store test_review_r1 test_store_import test_store_runs test_store_x1a \
  > "$LOGS/$LABEL.log" 2>&1
rc=$?
echo "rc=$rc wall=$(( $(date +%s) - t0 ))s" >> "$LOGS/$LABEL.meta"
rm -rf "$tmp"
echo "$LABEL rc=$rc :: $(grep -E '^Ran ' "$LOGS/$LABEL.log") :: $(tail -1 "$LOGS/$LABEL.log")"
