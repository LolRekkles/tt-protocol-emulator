#!/usr/bin/env bash
# Are the proofs able to fail? Plant one bug at a time in a copy of the RTL and
# require the named proof to reject it.   test/formal/mutants.sh [build dir]
set -uo pipefail
cd "$(dirname "$0")"
B="${1:-build}/mutants"; mkdir -p "$B"; B="$(cd "$B" && pwd)"

try() { # <name> <proof that must fail> <file> <sed expression>
  local d="$B/$1"; mkdir -p "$d/src"; cp ../../src/*.v "$d/src/"
  sed -i -e "$4" "$d/src/$3"
  if cmp -s "$d/src/$3" "../../src/$3"; then echo "BROKEN  $1: the edit changed nothing"; return 1; fi
  local out; out="$(PROOFS=$2 SRC="$d/src" ./run.sh "$d/build")"
  if grep -q "^FAILED  $2 " <<<"$out" && grep -qE "model found: FAIL|Called with -verify and proof did fail" "$d/build/$2.log"; then
    echo "caught  $1 (by $2)"
  else
    echo "MISSED  $1"; echo "$out"; return 1
  fi
}

rc=0; pids=()
run() { try "$@" & pids+=($!); (( ${#pids[@]} % 4 )) || wait_all; }
wait_all() { for p in "${pids[@]}"; do wait "$p" || rc=1; done; pids=(); }

run fifo_overflow      fifo   pe_fifo.v   's/do_push = push \&\& !full/do_push = push/'
run fifo_push_and_pop   fifo   pe_fifo.v   's/if (do_push) wp/if (do_push \&\& !do_pop) wp/'
run push_when_full     engine pe_engine.v 's/if (rx_full) stall = 1.b1;/if (1'"'"'b0) stall = 1'"'"'b1;/'
run sleeps_through     engine pe_engine.v 's/assign exec = .*/assign exec = tick \&\& dly == 5'"'"'d0;/'
run gate_no_restart    gating pe_engine.v 's/we || restart || exec || (tick/we || exec || (tick/'
run gate_no_divider    gating pe_engine.v 's/ || (divc != 16.d0)//'
run gate_lut_clear     gating pe_lut8.v   's/!rst_n || clear || |/!rst_n || |/'
run glitchy_icg        lemma  pe_icg.v    's/assign gclk = clk \& en_l/assign gclk = clk \& en/'
wait_all
exit $rc
