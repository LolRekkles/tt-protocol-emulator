`default_nettype none

// Standard-cell memory: D words x W bits written by the host, read in parallel.
// Each word is a row of latches opened by its own clock gate for the high
// phase of the clock after a write strobe, so the storage is never clocked
// except when it is written. The write data and address come straight from
// host-interface registers, which are stable for the whole write cycle.
// Simulation models each row as a flop on the gated clock (same cycle timing).
module pe_scm #(
    parameter integer W  = 16,
    parameter integer D  = 32,
    parameter integer AW = 5
) (
    input  wire          clk,
    input  wire          rst_n,
    input  wire          we,
    input  wire [AW-1:0] waddr,
    input  wire [W-1:0]  wdata,
    output wire [W*D-1:0] q
);
    genvar i;
    generate
        for (i = 0; i < D; i = i + 1) begin : g_row
            wire g;
            localparam [AW-1:0] IDX = i;
            pe_icg u_g (.clk(clk), .en(we && waddr == IDX), .gclk(g));
`ifdef SYNTHESIS
            genvar b;
            for (b = 0; b < W; b = b + 1) begin : g_bit
                sg13cmos5l_dlhrq_1 u_l (.D(wdata[b]), .GATE(g), .RESET_B(rst_n), .Q(q[i*W + b]));
            end
`else
            reg [W-1:0] r;
            // the latch cells' RESET_B is asynchronous, so the model's is too
            /* verilator lint_off SYNCASYNCNET */
            always @(posedge g or negedge rst_n)
                if (!rst_n) r <= {W{1'b0}};
                else        r <= wdata;
            /* verilator lint_on SYNCASYNCNET */
            assign q[i*W +: W] = r;
`endif
        end
    endgenerate
endmodule
