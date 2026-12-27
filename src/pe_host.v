`default_nettype none

// Host frame decoder: turns SPI bytes into register-bus reads and writes.
//
// One transaction per CS_n frame, MSB first:
//   write: {0, A[14:8]}  A[7:0]  D[31:24] D[23:16] D[15:8] D[7:0]
//   read : {1, A[14:8]}  A[7:0]  <turnaround>  D[31:24] D[23:16] D[15:8] D[7:0]
// MISO returns 0xA5 during byte 0 (sync byte), then 0x00 except the read data.
//
// reg_re pulses one clock after the address is complete (reads may have side
// effects, e.g. popping a FIFO); reg_rdata is captured on that clock.
// reg_we pulses one clock after the last data byte of a write.
module pe_host (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [7:0]  rx_byte,
    input  wire        rx_valid,
    input  wire        frame_start,
    output reg  [7:0]  tx_byte,
    output reg  [14:0] reg_addr,
    output reg  [31:0] reg_wdata,
    output reg         reg_we,
    output reg         reg_re,
    input  wire [31:0] reg_rdata
);

    localparam [7:0] SYNC_BYTE = 8'hA5;

    reg [2:0]  cnt;      // bytes received in this frame (saturates at 7)
    reg        is_read;
    reg [23:0] wbuf;
    reg [31:0] rbuf;

    // the decoder only changes on SPI byte/frame events and the strobes after them
    wire hclk;
    pe_icg u_hg (.clk(clk), .en(!rst_n || frame_start || rx_valid || reg_we || reg_re), .gclk(hclk));

    always @(posedge hclk) begin
        if (!rst_n) begin
            cnt       <= 3'd0;
            is_read   <= 1'b0;
            reg_addr  <= 15'd0;
            reg_wdata <= 32'd0;
            reg_we    <= 1'b0;
            reg_re    <= 1'b0;
            wbuf      <= 24'd0;
            rbuf      <= 32'd0;
        end else begin
            reg_we <= 1'b0;
            reg_re <= 1'b0;
            if (reg_re)
                rbuf <= reg_rdata;

            if (frame_start) begin
                cnt <= 3'd0;
            end else if (rx_valid) begin
                if (cnt != 3'd7)
                    cnt <= cnt + 3'd1;
                case (cnt)
                    3'd0: begin
                        is_read        <= rx_byte[7];
                        reg_addr[14:8] <= rx_byte[6:0];
                    end
                    3'd1: begin
                        reg_addr[7:0] <= rx_byte;
                        if (is_read) reg_re <= 1'b1;
                    end
                    3'd2, 3'd3, 3'd4: begin
                        if (!is_read) wbuf <= {wbuf[15:0], rx_byte};
                    end
                    3'd5: begin
                        if (!is_read) begin
                            reg_wdata <= {wbuf, rx_byte};
                            reg_we    <= 1'b1;
                        end
                    end
                    default: ;
                endcase
            end
        end
    end

    // Byte to send next: index 0 on frame_start, else index cnt+1.
    wire [2:0] nidx = cnt + 3'd1;
    always @* begin
        tx_byte = 8'h00;
        if (frame_start)
            tx_byte = SYNC_BYTE;
        else if (is_read) begin
            case (nidx)
                3'd3: tx_byte = rbuf[31:24];
                3'd4: tx_byte = rbuf[23:16];
                3'd5: tx_byte = rbuf[15:8];
                3'd6: tx_byte = rbuf[7:0];
                default: tx_byte = 8'h00;
            endcase
        end
    end

endmodule
