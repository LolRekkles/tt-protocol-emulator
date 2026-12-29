`default_nettype none
`timescale 1ns / 1ps

// Power-measurement wrapper: the cocotb test raises `dump_go` at the start of the
// measured window, so the VCD (and the power OpenSTA computes from it) covers only
// that window, not reset or program loading.
module pwr_tb (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       ena,
    input  wire [7:0] ui_in,
    input  wire [7:0] uio_in,
    output wire [7:0] uo_out,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe
);
    reg dump_go = 1'b0;
    reg [8*256-1:0] vcd;

    tt_um_lolrekkles_protoemu dut (
        .ui_in(ui_in), .uo_out(uo_out), .uio_in(uio_in), .uio_out(uio_out),
        .uio_oe(uio_oe), .ena(ena), .clk(clk), .rst_n(rst_n)
    );

    always @(posedge dump_go) begin
        if (!$value$plusargs("vcd=%s", vcd)) vcd = "power.vcd";
        $dumpfile(vcd);
        $dumpvars(0, dut);
    end
endmodule
