#!/usr/bin/env bash
set -euxo pipefail

arch="${1:?Usage: $0 <arm64|x86_64>}"
_root_dir="$(pwd)"
source "$_root_dir/devutils/shared.sh"

write_gn_args "$arch" ci

args_file="$_out_dir/args.gn"
# Drop the ephemeral per-runner sccache wrapper (0% cross-phase hit rate) and
# skip unused debug symbols/dSYM bundles to reduce compile, link, and archive work.
sed '/^cc_wrapper=/d; /^symbol_level=/d' "$args_file" > "$args_file.tmp"
cat >> "$args_file.tmp" <<'EOF'
symbol_level=0
enable_dsyms=false
EOF
mv "$args_file.tmp" "$args_file"

gn_gen
