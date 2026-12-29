`default_nettype none

// Integrated clock gate: gclk = clk while `en` (sampled while clk is low).
// Synthesis uses the IHP library ICG cell; simulation uses the equivalent
// latch + AND model (glitch-free: en can only change while clk is low).
module pe_icg (
    input  wire clk,
    input  wire en,
    output wire gclk
);
`ifdef SYNTHESIS
    sg13cmos5l_lgcp_1 u_icg (.CLK(clk), .GATE(en), .GCLK(gclk));
`else
    reg en_l;
    /* verilator lint_off LATCH */
    always @(clk or en)
        if (!clk) en_l = en;   // the ICG's enable latch (transparent while clk is low)
    /* verilator lint_on LATCH */
    assign gclk = clk & en_l;
`endif
endmodule
