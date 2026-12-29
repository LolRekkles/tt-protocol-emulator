`default_nettype none

// LUT helper: 8 LUT4s with fixed wiring (no routing fabric).
//
// Each LUT k has a 16-bit truth table and four 4-bit input selects choosing
// from 16 signals:
//   src[0..5]  = IN-window pins 0..5 (synchronised)
//   src[6]     = value this engine drives on its OUT-window pin 0
//   src[7]     = value this engine drives on its side-set pin 0
//   src[8..15] = registered outputs q0..q7 of the 8 LUTs (feedback, no comb loops)
// f_k = tt_k[{in3, in2, in1, in0}].  q_k <= f_k every clock, or only on engine
// ticks if `tick_clk` is set. The LUT's output is f_k (direct) or q_k
// (registered). If pin_en, the output overrides the engine's OUT value on pin
// `pin` (0..19).
//
// Register file (host): addr 0..7 = {sel[15:0], tt[15:0]} of LUT addr,
//                       addr 8..15 = ctrl {pin[4:0], pin_en, tick_clk, registered}.
module pe_lut8 (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        clear,       // engine restart: clears q
    input  wire        tick,        // engine tick
    input  wire [7:0]  ext,         // src[7:0]
    input  wire        we,
    input  wire [3:0]  addr,
    input  wire [31:0] wdata,
    output reg  [31:0] rdata,
    output wire [7:0]  out,
    output reg  [19:0] ovr_en,
    output reg  [19:0] ovr_val
);

    // truth tables + input selects: 8 x 32-bit latch SCM, word k = {sel_k, tt_k}
    wire [255:0] tab;
    pe_scm #(.W(32), .D(8), .AW(3)) u_tab (
        .clk(clk), .rst_n(rst_n), .we(we && !addr[3]),
        .waddr(addr[2:0]), .wdata(wdata), .q(tab)
    );
    // control bytes: 8 x 8-bit latch SCM, byte k = {pin[4:0], pin_en, tick_clk, registered}
    wire [63:0] ctl;
    pe_scm #(.W(8), .D(8), .AW(3)) u_ctl (
        .clk(clk), .rst_n(rst_n), .we(we && addr[3]),
        .waddr(addr[2:0]), .wdata(wdata[7:0]), .q(ctl)
    );
    wire [7:0] c_reg, c_tick, c_pen;
    wire [4:0] c_pin [0:7];
    reg  [7:0] q;

    wire [15:0] src = {q, ext};
    wire [7:0]  f;

    genvar k;
    generate
        for (k = 0; k < 8; k = k + 1) begin : g_lut
            wire [15:0] tt_k  = tab[32*k +: 16];
            wire [15:0] sel_k = tab[32*k + 16 +: 16];
            wire [3:0] idx = {src[sel_k[15:12]], src[sel_k[11:8]], src[sel_k[7:4]], src[sel_k[3:0]]};
            assign f[k] = tt_k[idx];
            assign c_reg[k]  = ctl[8*k];
            assign c_tick[k] = ctl[8*k + 1];
            assign c_pen[k]  = ctl[8*k + 2];
            assign c_pin[k]  = ctl[8*k + 3 +: 5];
            assign out[k] = c_reg[k] ? q[k] : f[k];
        end
    endgenerate

    // q_k loads f_k every clock (or every engine tick if tick_clk). Its clock is
    // gated off on cycles where no q bit would change, so idle LUTs cost nothing.
    wire [7:0] q_load = ~c_tick | {8{tick}};
    wire       q_en   = !rst_n || clear || |((f ^ q) & q_load);
    wire       q_clk;
    pe_icg u_qg (.clk(clk), .en(q_en), .gclk(q_clk));

    integer i;
    always @(posedge q_clk) begin
        if (!rst_n || clear)
            q <= 8'd0;
        else
            for (i = 0; i < 8; i = i + 1)
                if (q_load[i]) q[i] <= f[i];
    end

    always @* begin
        if (!addr[3])
            rdata = tab[32*addr[2:0] +: 32];
        else
            rdata = {24'd0, ctl[8*addr[2:0] +: 8]};
    end

    integer p, j;
    always @* begin
        ovr_en  = 20'd0;
        ovr_val = 20'd0;
        for (p = 0; p < 20; p = p + 1)
            for (j = 0; j < 8; j = j + 1)
                if (c_pen[j] && c_pin[j] == p[4:0]) begin
                    ovr_en[p]  = 1'b1;
                    ovr_val[p] = out[j];
                end
    end

endmodule
