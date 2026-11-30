#!/usr/bin/env bash
set -euo pipefail

workspace="$(pwd)"
out_dir="$workspace/build/src/out/Default"

mkdir -p "$workspace/upload_logs"

shopt -s nullglob
for log in "$workspace"/*.log; do
  cp "$log" "$workspace/upload_logs/"
done
shopt -u nullglob

for siso_file in args.gn siso_output siso_explain siso_crash siso.INFO siso_metrics.json; do
  if [ -r "$out_dir/$siso_file" ]; then
    cp -L "$out_dir/$siso_file" "$workspace/upload_logs/$siso_file"
  fi
done
