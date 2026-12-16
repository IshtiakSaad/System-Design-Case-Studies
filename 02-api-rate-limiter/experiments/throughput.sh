#!/usr/bin/env sh
# E5: server-side throughput of each script on one Redis node.
# Runs redis-benchmark inside the Redis container, so the Docker network is not measured.
#
#   docker run -d --rm --name rl-redis redis:7-alpine
#   sh experiments/throughput.sh rl-redis
#
# Each request hits a random one of 1,000,000 keys (__rand_int__), like many distinct clients.
set -eu
C="${1:-rl-redis}"
DIR="$(cd "$(dirname "$0")/../limiter/lua" && pwd)"
N=1000000

run() {  # name, then the command to benchmark
  name="$1"; shift
  printf '%-18s ' "$name"
  docker exec "$C" redis-benchmark -q -n "$N" -c 50 -P 16 -r 1000000 "$@" | tr '\r' '\n' | grep -o '[0-9.]* requests per second' | tail -1
}

load() { docker exec -i "$C" sh -c 'redis-cli -x SCRIPT LOAD' < "$DIR/$1.lua"; }

TB=$(load token_bucket)
FW=$(load fixed_window)
SC=$(load sliding_window_counter)
docker exec "$C" redis-cli FLUSHALL >/dev/null

run "INCR (baseline)"  INCR 'rl:{__rand_int__}:plain'
run "fixed window"     EVALSHA "$FW" 1 'rl:{__rand_int__}:fw' 100 600000 1
run "token bucket"     EVALSHA "$TB" 1 'rl:{__rand_int__}:tb' 100 10 1
run "sliding counter"  EVALSHA "$SC" 1 'rl:{__rand_int__}:sc' 100 600000 1
docker exec "$C" redis-cli FLUSHALL >/dev/null
