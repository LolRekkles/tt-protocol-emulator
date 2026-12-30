// Stand-in for src/pe_icg.v: keeps every clock gate as a cell, so gates.py can
// turn "flop on a gated clock" into "flop with an enable" (lemma: icg_lemma.v).
(* blackbox *)
module pe_icg (input wire clk, input wire en, output wire gclk);
endmodule
