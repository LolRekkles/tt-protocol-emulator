`default_nettype none

// 4-entry x 32-bit FIFO. Push when full and pop when empty are ignored.
// Push and pop may happen on the same clock. `clear` empties it.
module pe_fifo (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        clear,
    input  wire        push,
    input  wire [31:0] din,
    input  wire        pop,
    output wire [31:0] head,
    output reg  [2:0]  level,
    output wire        full,
    output wire        empty
);

    reg [31:0] mem [0:3];
    reg [1:0]  rp, wp;

    assign full  = (level == 3'd4);
    assign empty = (level == 3'd0);
    assign head  = mem[rp];

    wire do_push = push && !full;
    wire do_pop  = pop && !empty;

    always @(posedge clk) begin
        if (do_push)
            mem[wp] <= din;
    end

    always @(posedge clk) begin
        if (!rst_n || clear) begin
            rp    <= 2'd0;
            wp    <= 2'd0;
            level <= 3'd0;
        end else begin
            if (do_push) wp <= wp + 2'd1;
            if (do_pop)  rp <= rp + 2'd1;
            case ({do_push, do_pop})
                2'b10:   level <= level + 3'd1;
                2'b01:   level <= level - 3'd1;
                default: ;
            endcase
        end
    end

endmodule
