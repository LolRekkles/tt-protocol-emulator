// Lemma used by gates.py: a flop behind src/pe_icg.v behaves exactly like a flop
// on the free-running clock with `en` as its enable, for every sequence of `en`
// and `d` launched by rising clock edges (which is how the whole chip works).
module icg_lemma;
    (* gclk *) wire step;           // the solver's time step, faster than clk
    reg clk = 0;
    always @(posedge step) clk <= !clk;

    (* anyseq *) wire en_any, d_any;
    reg en = 0, d = 0;
    always @(posedge clk) begin
        en <= en_any;
        d  <= d_any;
    end

    wire g;
    pe_icg u (.clk(clk), .en(en), .gclk(g));
    reg q_gated = 0, q_enable = 0;
    always @(posedge g) q_gated <= d;
    always @(posedge clk) if (en) q_enable <= d;

    always @(posedge step) assert (q_gated == q_enable);
endmodule
