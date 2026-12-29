/*
 * Copyright (c) 2026 LolRekkles
 * SPDX-License-Identifier: Apache-2.0
 *
 * Protocol Emulator: NE small programmable protocol engines, loaded and
 * controlled over a 4-pin SPI host link. See docs/architecture.md.
 */

`default_nettype none
/* verilator lint_off DECLFILENAME */  // project.v is the Tiny Tapeout template name for the top module

module tt_um_lolrekkles_protoemu #(
    parameter integer NE = 2          // number of engines (1..4); 3 and 4 overflow Metal3 in 8x4 tiles
) (
    input  wire [7:0] ui_in,    // Dedicated inputs
    output wire [7:0] uo_out,   // Dedicated outputs
    input  wire [7:0] uio_in,   // IOs: Input path
    output wire [7:0] uio_out,  // IOs: Output path
    output wire [7:0] uio_oe,   // IOs: Enable path (active high: 0=input, 1=output)
    input  wire       ena,      // always 1 when the design is powered, so you can ignore it
    input  wire       clk,      // clock
    input  wire       rst_n     // reset_n - low to reset
);

    localparam [31:0] CHIP_ID = 32'h5045_0001;   // "PE", version 1
    localparam [7:0]  VERSION = 8'd1;
    localparam [3:0]  NE4     = NE[3:0];

    // ------------------------------------------------------------ host link
    wire [7:0]  rx_byte, tx_byte;
    wire        rx_valid, frame_start, frame_end, miso;
    wire [14:0] reg_addr;
    wire [31:0] reg_wdata;
    wire        reg_we, reg_re;
    reg  [31:0] reg_rdata;

    pe_spi_target u_spi (
        .clk(clk), .rst_n(rst_n),
        .sck(ui_in[0]), .cs_n(ui_in[1]), .mosi(ui_in[2]), .miso(miso),
        .rx_byte(rx_byte), .rx_valid(rx_valid),
        .frame_start(frame_start), .frame_end(frame_end),
        .tx_byte(tx_byte)
    );

    pe_host u_host (
        .clk(clk), .rst_n(rst_n),
        .rx_byte(rx_byte), .rx_valid(rx_valid), .frame_start(frame_start),
        .tx_byte(tx_byte),
        .reg_addr(reg_addr), .reg_wdata(reg_wdata),
        .reg_we(reg_we), .reg_re(reg_re), .reg_rdata(reg_rdata)
    );

    wire [6:0] page = reg_addr[14:8];
    wire [7:0] off  = reg_addr[7:0];
    wire       g_sel = (page == 7'd0);
    wire       g_we  = reg_we && g_sel;

    // ------------------------------------------------------- global registers
    reg  [31:0]   scratch;
    reg  [NE-1:0] run;
    reg  [7:0]    events;
    wire [NE-1:0] restart = (g_we && off == 8'h03) ? reg_wdata[8 +: NE] : {NE{1'b0}};

    // --------------------------------------------------------------- pins
    // P0..P7 = uio (bidirectional), P8..P14 = uo[0..6] (output only, reads back
    // the driven value), P15..P19 = ui[3..7] (input only).
    reg  [19:0] pin_val, pin_oen;
    reg  [19:0] psync1, psync2;
    wire [19:0] pins_raw = {ui_in[7:3], pin_val[14:8], uio_in};

    always @(posedge clk) begin
        if (!rst_n) begin
            psync1 <= 20'd0;
            psync2 <= 20'd0;
        end else begin
            psync1 <= pins_raw;
            psync2 <= psync1;
        end
    end

    // ------------------------------------------------------------- engines
    wire [19:0] e_out  [0:NE-1];
    wire [19:0] e_oe   [0:NE-1];
    wire [19:0] e_mask [0:NE-1];
    wire [7:0]  e_evs  [0:NE-1];
    wire [7:0]  e_evc  [0:NE-1];
    wire [31:0] e_rdata[0:NE-1];
    wire [NE-1:0] e_active;

    genvar e;
    generate
        for (e = 0; e < NE; e = e + 1) begin : g_eng
            localparam [6:0] PG = e + 1;
            wire sel = (page == PG);
            pe_engine u_eng (
                .clk(clk), .rst_n(rst_n),
                .run(run[e]), .restart(restart[e]),
                .addr(off), .wdata(reg_wdata),
                .we(reg_we && sel), .re(reg_re && sel),
                .rdata(e_rdata[e]),
                .pins_in(psync2),
                .pin_out(e_out[e]), .pin_oe(e_oe[e]), .pin_mask(e_mask[e]),
                .ev_flags(events), .ev_set(e_evs[e]), .ev_clr(e_evc[e]),
                .active(e_active[e])
            );
        end
    endgenerate

    // pin mux: the highest-numbered engine that owns a pin drives it
    integer p, k;
    always @* begin
        pin_val = 20'd0;
        pin_oen = 20'd0;
        for (p = 0; p < 20; p = p + 1)
            for (k = 0; k < NE; k = k + 1)
                if (e_mask[k][p]) begin
                    pin_val[p] = e_out[k][p];
                    pin_oen[p] = e_oe[k][p];
                end
    end

    // event flags: set wins over clear
    reg [7:0] ev_set_all, ev_clr_all;
    integer m;   // each always block gets its own loop variable
    always @* begin
        ev_set_all = (g_we && off == 8'h05) ? reg_wdata[7:0]  : 8'd0;
        ev_clr_all = (g_we && off == 8'h05) ? reg_wdata[15:8] : 8'd0;
        for (m = 0; m < NE; m = m + 1) begin
            ev_set_all = ev_set_all | e_evs[m];
            ev_clr_all = ev_clr_all | e_evc[m];
        end
    end

    // global registers are clocked only on host writes and event changes
    wire gclk_g;
    pe_icg u_gg (.clk(clk), .en(!rst_n || g_we || (|ev_set_all) || (|ev_clr_all)), .gclk(gclk_g));

    always @(posedge gclk_g) begin
        if (!rst_n) begin
            scratch <= 32'd0;
            run     <= {NE{1'b0}};
            events  <= 8'd0;
        end else begin
            if (g_we && off == 8'h01) scratch <= reg_wdata;
            if (g_we && off == 8'h03) run <= reg_wdata[NE-1:0];
            events <= (events & ~ev_clr_all) | ev_set_all;
        end
    end

    // ------------------------------------------------------------ host reads
    integer r;
    always @* begin
        reg_rdata = 32'd0;
        r = 0;
        if (g_sel) begin
            case (off)
                8'h00: reg_rdata = CHIP_ID;
                8'h01: reg_rdata = scratch;
                8'h02: reg_rdata = {VERSION, 8'd8, 4'd4, 8'd32, NE4};
                8'h03: reg_rdata = {{(32-NE){1'b0}}, run};
                8'h04: reg_rdata = {{(32-NE){1'b0}}, e_active};
                8'h05: reg_rdata = {24'd0, events};
                8'h06: reg_rdata = {12'd0, psync2};
                8'h07: reg_rdata = {12'd0, pin_val};
                8'h08: reg_rdata = {12'd0, pin_oen};
                default: ;
            endcase
        end else begin
            for (r = 0; r < NE; r = r + 1)
                if ({25'd0, page} == r + 1) reg_rdata = e_rdata[r];
        end
    end

    assign uo_out  = {miso, pin_val[14:8]};
    assign uio_out = pin_val[7:0];
    assign uio_oe  = pin_oen[7:0];

    wire _unused = &{ena, frame_end, 1'b0};

endmodule
