#!/usr/bin/env bash
set -euxo pipefail

arch="${1:?Usage: $0 <arm64|x86_64>}"
_root_dir="$(pwd)"
source "$_root_dir/devutils/shared.sh"

epoch_job_start="$(tr -d '[:space:]' < "$_root_dir/epoch_job_start.txt")"
# Leave one hour of the six-hour job limit for checkpoint archiving and upload.
remaining_time=$(( 360*60 - 60*60 - $(date +%s) + epoch_job_start ))
if [ "$remaining_time" -le 0 ]; then
  echo "::error::No build time left in this phase for $arch (remaining: ${remaining_time}s)." >&2
  exit 1
fi

cd "$_src_dir"
export SISO_PATH="${SISO_PATH:-$_siso_path}"

date +%s | tee -a "$_root_dir/build_times_$arch.log"
echo "status=running" >> "$GITHUB_OUTPUT"

error_code=0
timeout -k 7m -s SIGTERM "${remaining_time}s" \
  python3 "$_depot_tools_dir/autoninja.py" -C "$_out_dir" chrome chrome/installer/mac || error_code=$?

if [ "$error_code" -eq 124 ]; then
  exit 0
fi
if [ "$error_code" -ne 0 ]; then
  exit "$error_code"
fi

date +%s | tee "$_root_dir/build_finished_$arch.log"
echo "status=finished" >> "$GITHUB_OUTPUT"
