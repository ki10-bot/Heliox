#!/usr/bin/env bash
set -euxo pipefail

tmp_dir="$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/heliox-resources.XXXXXX")"
trap 'rm -rf "$tmp_dir"' EXIT
tmp_archive="$tmp_dir/build_resources.tar.zst"

# Remove this job's start timestamp so Phase 1 keeps its own epoch_job_start.txt,
# write the archive outside the directory being packed, and preserve nanosecond
# timestamps via PAX headers.
rm -f ./epoch_job_start.txt
COPYFILE_DISABLE=1 tar --format=pax \
  --exclude='.git' \
  --exclude='./.git' \
  --exclude='helium-chromium/.git' \
  --exclude='./helium-chromium/.git' \
  --exclude='heliox/.git' \
  --exclude='./heliox/.git' \
  --exclude='epoch_job_start.txt' \
  --exclude='./epoch_job_start.txt' \
  --exclude='upload_build_resources' \
  --exclude='./upload_build_resources' \
  -c -f - . | zstd -11 -T0 -o "$tmp_archive"

mkdir -p upload_build_resources
mv "$tmp_archive" upload_build_resources/build_resources.tar.zst
(cd upload_build_resources && sha256sum ./build_resources.tar.zst > ./build_resources_sums.txt)

shopt -s nullglob
for log in ./*.log; do
  cp "$log" upload_build_resources/
done
shopt -u nullglob
