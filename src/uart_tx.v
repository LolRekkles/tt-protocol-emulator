`default_nettype none

// Warm-up block: fixed-function 8N1 UART transmitter.
// Not part of the chip (the protocol engines run UART in firmware); kept as the
// learning exercise from Plan 1, Task 2, with its own unit tests in test/unit.
module uart_tx #(parameter integer CLKS_PER_BIT = 434) (
    input  wire       clk,
    input  wire       rst_n,
    input  wire [7:0] data,
    input  wire       valid,
    output wire       ready,   // 1 when idle and able to accept a byte
    output reg        tx       // serial line, 1 when idle
);

    localparam [1:0] IDLE  = 2'd0,
                     START = 2'd1,
                     DATA  = 2'd2,
                     STOP  = 2'd3;

    localparam integer CW = $clog2(CLKS_PER_BIT);

    reg [1:0]    state;
    reg [CW-1:0] clk_cnt;   // clocks spent in the current bit, 0 .. CLKS_PER_BIT-1
    reg [2:0]    bit_idx;   // which data bit is on the line, 0 .. 7
    reg [7:0]    shreg;     // copy of `data`, taken at the handshake

    wire bit_done = (clk_cnt == CW'(CLKS_PER_BIT - 1));

    always @(posedge clk) begin
        if (!rst_n) begin
            state   <= IDLE;
            tx      <= 1'b1;
            clk_cnt <= 0;
            bit_idx <= 3'd0;
            shreg   <= 8'd0;
        end else begin
            case (state)
                IDLE: begin
                    tx      <= 1'b1;
                    clk_cnt <= 0;
                    if (valid) begin          // ready is 1 in IDLE, so this is the handshake
                        shreg <= data;
                        tx    <= 1'b0;        // start bit begins on the next clock
                        state <= START;
                    end
                end
                START: begin
                    if (bit_done) begin
                        clk_cnt <= 0;
                        bit_idx <= 3'd0;
                        tx      <= shreg[0];  // LSB first
                        state   <= DATA;
                    end else begin
                        clk_cnt <= clk_cnt + 1'b1;
                    end
                end
                DATA: begin
                    if (bit_done) begin
                        clk_cnt <= 0;
                        if (bit_idx == 3'd7) begin
                            tx    <= 1'b1;    // stop bit
                            state <= STOP;
                        end else begin
                            bit_idx <= bit_idx + 1'b1;
                            tx      <= shreg[bit_idx + 1'b1];
                        end
                    end else begin
                        clk_cnt <= clk_cnt + 1'b1;
                    end
                end
                STOP: begin
                    if (bit_done) begin
                        clk_cnt <= 0;
                        state   <= IDLE;
                    end else begin
                        clk_cnt <= clk_cnt + 1'b1;
                    end
                end
            endcase
        end
    end

    assign ready = (state == IDLE);

endmodule
