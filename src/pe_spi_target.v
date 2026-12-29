`default_nettype none

// SPI target (mode 0, MSB first) for the host link.
// SCK/CS_n/MOSI are asynchronous to clk, so each passes through a 2-flop
// synchroniser; edges are detected on the synchronised copies. Host SCK must
// therefore be <= clk/8.
//
// - rx_byte/rx_valid: a received byte, rx_valid is a 1-clock pulse.
// - frame_start/frame_end: 1-clock pulses when CS_n falls/rises.
// - tx_byte is sampled on the frame_start clock and on each rx_valid clock; it
//   is the byte sent on MISO during the *next* byte time.
module pe_spi_target (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       sck,
    input  wire       cs_n,
    input  wire       mosi,
    output wire       miso,
    output reg  [7:0] rx_byte,
    output reg        rx_valid,
    output wire       frame_start,
    output wire       frame_end,
    input  wire [7:0] tx_byte
);

    reg [2:0] sck_s, cs_s;
    reg [1:0] mosi_s;

    always @(posedge clk) begin
        if (!rst_n) begin
            sck_s  <= 3'b000;
            cs_s   <= 3'b111;
            mosi_s <= 2'b00;
        end else begin
            sck_s  <= {sck_s[1:0], sck};
            cs_s   <= {cs_s[1:0], cs_n};
            mosi_s <= {mosi_s[0], mosi};
        end
    end

    wire cs_low  = ~cs_s[1];
    wire sck_r   = sck_s[1] & ~sck_s[2] & cs_low;
    wire sck_f   = ~sck_s[1] & sck_s[2] & cs_low;
    assign frame_start = ~cs_s[1] & cs_s[2];
    assign frame_end   = cs_s[1] & ~cs_s[2];

    reg [2:0] bitcnt;
    reg [6:0] rx_sh;
    reg [7:0] tx_sh;

    always @(posedge clk) begin
        if (!rst_n) begin
            bitcnt   <= 3'd0;
            rx_sh    <= 7'd0;
            tx_sh    <= 8'd0;
            rx_byte  <= 8'd0;
            rx_valid <= 1'b0;
        end else begin
            rx_valid <= 1'b0;
            if (!cs_low) begin
                bitcnt <= 3'd0;
            end else if (sck_r) begin
                bitcnt <= bitcnt + 3'd1;
                rx_sh  <= {rx_sh[5:0], mosi_s[1]};
                if (bitcnt == 3'd7) begin
                    rx_byte  <= {rx_sh, mosi_s[1]};
                    rx_valid <= 1'b1;
                end
            end

            if (frame_start || rx_valid)
                tx_sh <= tx_byte;
            else if (sck_f && bitcnt != 3'd0)
                tx_sh <= {tx_sh[6:0], 1'b0};
        end
    end

    assign miso = cs_low & tx_sh[7];

endmodule
