#!/usr/bin/env bash
# Formal proofs. Needs only Yosys (0.40 or newer) and Python 3.
#   test/formal/run.sh [build dir]      exit code 0 = everything proved
# SRC=<dir> proves another copy of the RTL and PROOFS="fifo ..." runs only some
# proofs (mutants.sh uses both to check that broken RTL fails).
set -uo pipefail
cd "$(dirname "$0")"
SRC="$(cd "${SRC:-../../src}" && pwd)"
B="${1:-build}"; mkdir -p "$B"; B="$(cd "$B" && pwd)"
RTL="$SRC/project.v $SRC/pe_spi_target.v $SRC/pe_host.v $SRC/pe_fifo.v $SRC/pe_lut8.v $SRC/pe_engine.v $SRC/pe_scm.v"
TOP=tt_um_lolrekkles_protoemu
INDUCT="sat -tempinduct -prove-asserts -set-assumes -seq 1 -maxsteps 12 -verify"

flat() { # <module> <output>: flattened netlist that keeps the clock gates as cells
  yosys -q -p "read_verilog -sv -nosynthesis icg_box.v $RTL; hierarchy -top $1; proc; flatten; opt_clean; write_json $2"
}

lemma() {
  yosys -p "read_verilog -formal icg_lemma.v $SRC/pe_icg.v; prep -top icg_lemma -flatten; clk2fflogic; opt_clean; $INDUCT"
}

fifo() {
  flat pe_fifo "$B/fifo.json" && python3 gates.py "$B/fifo.json" "$B/fifo_en.json" &&
  yosys -p "read_json $B/fifo_en.json; expose w:rp w:wp w:g_ent*.r; read_verilog -formal fifo_props.v;
            prep -top fifo_props -flatten; async2sync; dffunmap; opt_clean; $INDUCT"
}

engine() {
  flat pe_engine "$B/engine.json" && python3 gates.py "$B/engine.json" "$B/engine_en.json" &&
  yosys -p "read_json $B/engine_en.json;
            expose w:x w:y w:isr w:osr w:pout w:poe w:isr_cnt w:osr_cnt w:pc w:dly w:tx_level w:rx_level w:exec w:stall w:tick w:sleeping w:is_wait w:wait_ok w:tx_pop w:rx_push w:tx_empty w:rx_full w:sc;
            read_verilog -formal engine_props.v; prep -top engine_props -flatten; async2sync; dffunmap; opt_clean; $INDUCT"
}

gating() { # whole chip: every state, every input
  flat $TOP "$B/chip.json" && python3 gates.py "$B/chip.json" "$B/chip_check.json" --check &&
  yosys -p "read_json $B/chip_check.json; async2sync; dffunmap; opt_clean; stat; sat -seq 1 -prove-asserts -verify"
}

PROOFS="${PROOFS:-lemma fifo engine gating}"
pids=()
for p in $PROOFS; do ( $p ) > "$B/$p.log" 2>&1 & pids+=($!); done
rc=0; i=0
for p in $PROOFS; do
  if wait "${pids[$i]}"; then echo "PROVED  $p"; else echo "FAILED  $p (see $B/$p.log)"; rc=1; fi
  i=$((i + 1))
done
exit $rc
