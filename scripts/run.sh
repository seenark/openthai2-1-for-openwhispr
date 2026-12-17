#!/usr/bin/env bash
# Start the OpenThai server, wait until it is ready, then start the Shim. Ctrl+C stops both.
set -uo pipefail
cd "$(dirname "$0")/.."

server_pid=""
shim_pid=""
cleanup() {
  trap - INT TERM EXIT
  for pid in "$shim_pid" "$server_pid"; do
    [ -n "$pid" ] && kill "$pid" 2>/dev/null
  done
  wait 2>/dev/null
}
trap cleanup INT TERM EXIT

mise run serve &
server_pid=$!

echo "Waiting for the OpenThai server (model load can take a minute or more)..."
until curl -fs -o /dev/null http://127.0.0.1:18081/v1/health; do
  if ! kill -0 "$server_pid" 2>/dev/null; then
    echo "OpenThai server exited before becoming ready" >&2
    exit 1
  fi
  sleep 1
done

mise run shim &
shim_pid=$!
while kill -0 "$server_pid" 2>/dev/null && kill -0 "$shim_pid" 2>/dev/null; do
  sleep 1
done
