#!/usr/bin/env bash
# A folder published to the bucket worldwide-tv of Cloudflare R2, served at https://cdn.worldwide-tv.dev/<prefix>/.
#
#     r2.sh <folder> <prefix> [<long-lived pattern>]
#
# rclone is configured by the RCLONE_CONFIG_R2_* variables of the workflow (keys in the R2_* secrets). Files are
# compared by checksum: only the files changed are sent, and a file gone from <folder> is deleted from the bucket.
# The files matching <long-lived pattern> (relative to <folder>, e.g. 'logos/**') are kept a day in caches, the others
# 5 minutes.
set -euo pipefail
folder=$1 prefix=$2 long=${3:-}
version=v1.68.2

if ! command -v rclone > /dev/null; then
  curl -fsSL -o /tmp/rclone.zip "https://downloads.rclone.org/$version/rclone-$version-linux-amd64.zip"
  unzip -q -o /tmp/rclone.zip -d /tmp
  sudo install -m 755 "/tmp/rclone-$version-linux-amd64/rclone" /usr/local/bin/rclone
fi

opts=(--checksum --fast-list --transfers 32 --checkers 64 --retries 5 --stats 60s --stats-one-line)
if [ -n "$long" ]; then
  # excluded files are neither sent nor deleted by this pass: the second one handles them
  rclone sync "$folder" "r2:worldwide-tv/$prefix" "${opts[@]}" --exclude "$long" \
    --header-upload 'Cache-Control: public, max-age=300'
  rclone sync "$folder" "r2:worldwide-tv/$prefix" "${opts[@]}" --include "$long" \
    --header-upload 'Cache-Control: public, max-age=86400'
else
  rclone sync "$folder" "r2:worldwide-tv/$prefix" "${opts[@]}" --header-upload 'Cache-Control: public, max-age=300'
fi
echo "published to https://cdn.worldwide-tv.dev/$prefix/"
