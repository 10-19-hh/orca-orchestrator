#!/bin/sh
# Usage: run_all.sh WORKTREE SCRATCH
# Three full unittest runs of origin/main 450de414 on macOS:
#   ci-plain, ci-tui (Data volume, case-insensitive APFS, worktree checkout)
#   cs-tui (temporary case-sensitive APFS sparse image, clean git archive)
set -u
WT=$1 S=$2 SHA=450de414f7061523e889f736d44ce13ccbdd974c
LOGS=$S/logs
mkdir -p "$LOGS"

fs_of() { diskutil info "$(df "$1" | tail -1 | awk '{print $NF}')" | sed -n 's/.*File System Personality: *//p'; }

run_one() { # LABEL VENV DIR TMPROOT
  label=$1 venv=$2 dir=$3
  tmp=$4/tmp-$label
  mkdir -p "$tmp"
  {
    echo "label=$label sha=$SHA"
    echo "dir=$dir"
    echo "fs=$(fs_of "$dir")"
    echo "python=$("$venv/bin/python" -c 'import sys;print(sys.version.split()[0])')"
    echo "start=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  } > "$LOGS/$label.meta"
  cd "$dir" || exit 1
  t0=$(date +%s)
  env -i HOME="$HOME" PATH=/usr/bin:/bin LANG=en_US.UTF-8 TMPDIR="$tmp" \
    PYTHONPATH=src:tests \
    "$venv/bin/python" -c 'import orca_orchestrator,sys;print("orca_orchestrator=" + orca_orchestrator.__file__);print("env_orca=" + ",".join(k for k in __import__("os").environ if k.startswith("ORCA_")))' >> "$LOGS/$label.meta" 2>&1
  env -i HOME="$HOME" PATH=/usr/bin:/bin LANG=en_US.UTF-8 TMPDIR="$tmp" \
    PYTHONPATH=src:tests \
    "$venv/bin/python" -m unittest discover -s tests -v > "$LOGS/$label.log" 2>&1
  rc=$?
  t1=$(date +%s)
  {
    echo "rc=$rc wall=$((t1 - t0))s"
    echo "end=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "tmp_leftover=$(find "$tmp" -mindepth 1 -maxdepth 1 | wc -l | tr -d ' ')"; echo "git_status_lines=$(git -C "$dir" status --porcelain 2>/dev/null | wc -l | tr -d ' ')"
  } >> "$LOGS/$label.meta"
  rm -rf "$tmp"
  echo "$label rc=$rc $((t1 - t0))s :: $(grep -E '^Ran ' "$LOGS/$label.log") :: $(tail -1 "$LOGS/$label.log")" >> "$LOGS/run-summary.txt"
}

: > "$LOGS/run-summary.txt"
run_one ci-plain "$S/venv-plain" "$WT" "$S"
run_one ci-tui "$S/venv-tui" "$WT" "$S"

# Case-sensitive APFS
IMG=$S/mmcs.sparseimage MNT=$S/mnt-cs
{
  echo "create $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  hdiutil create -size 2g -type SPARSE -fs "Case-sensitive APFS" -volname mmcs "$IMG" 2>&1
  mkdir -p "$MNT"
  hdiutil attach -nobrowse -mountpoint "$MNT" "$IMG" 2>&1
  echo "fs=$(fs_of "$MNT")"
} > "$LOGS/cs-setup.txt"
IMGFILE=$IMG
mkdir -p "$MNT/work"
git -C "$WT" archive "$SHA" | tar -xf - -C "$MNT/work"
echo "archive_files=$(find "$MNT/work" -type f | wc -l | tr -d ' ')" >> "$LOGS/cs-setup.txt"
run_one cs-tui "$S/venv-tui" "$MNT/work" "$MNT"
cd "$S"
{
  echo "cleanup $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "fs before detach: $(fs_of "$MNT")"
  hdiutil detach "$MNT" 2>&1 && echo "detach: ok"
  echo "still mounted at mountpoint: $(mount | grep -c " $MNT ")"
  rm -f "$IMGFILE" && echo "image file removed: $([ -e "$IMGFILE" ] && echo no || echo yes)"
  rmdir "$MNT" 2>/dev/null; echo "mountpoint dir remaining: $([ -e "$MNT" ] && echo yes || echo no)"
  echo "volumes now: $(ls /Volumes | tr '\n' ' ')"
} > "$LOGS/cleanup.txt" 2>&1
echo DONE >> "$LOGS/run-summary.txt"
