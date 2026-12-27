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

    reg [15:0] tt  [0:7];
    reg [15:0] sel [0:7];
    reg [7:0]  c_reg, c_tick, c_pen;
    reg [4:0]  c_pin [0:7];
    reg [7:0]  q;

    wire [15:0] src = {q, ext};
    wire [7:0]  f;

    genvar k;
    generate
        for (k = 0; k < 8; k = k + 1) begin : g_lut
            wire [3:0] s0 = sel[k][3:0];
            wire [3:0] s1 = sel[k][7:4];
            wire [3:0] s2 = sel[k][11:8];
            wire [3:0] s3 = sel[k][15:12];
            wire [3:0] idx = {src[s3], src[s2], src[s1], src[s0]};
            assign f[k] = tt[k][idx];
            assign out[k] = c_reg[k] ? q[k] : f[k];
        end
    endgenerate

    integer i;
    always @(posedge clk) begin
        if (!rst_n) begin
            for (i = 0; i < 8; i = i + 1) begin
                tt[i]  <= 16'd0;
                sel[i] <= 16'd0;
            end
        end else if (we && !addr[3]) begin
            tt[addr[2:0]]  <= wdata[15:0];
            sel[addr[2:0]] <= wdata[31:16];
        end
    end

    always @(posedge clk) begin
        if (!rst_n) begin
            c_reg  <= 8'd0;
            c_tick <= 8'd0;
            c_pen  <= 8'd0;
            for (i = 0; i < 8; i = i + 1) c_pin[i] <= 5'd0;
            q <= 8'd0;
        end else begin
            if (we && addr[3]) begin
                c_reg[addr[2:0]]  <= wdata[0];
                c_tick[addr[2:0]] <= wdata[1];
                c_pen[addr[2:0]]  <= wdata[2];
                c_pin[addr[2:0]]  <= wdata[7:3];
            end
            for (i = 0; i < 8; i = i + 1)
                if (clear)
                    q[i] <= 1'b0;
                else if (!c_tick[i] || tick)
                    q[i] <= f[i];
        end
    end

    always @* begin
        if (!addr[3])
            rdata = {sel[addr[2:0]], tt[addr[2:0]]};
        else
            rdata = {24'd0, c_pin[addr[2:0]], c_pen[addr[2:0]], c_tick[addr[2:0]], c_reg[addr[2:0]]};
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
