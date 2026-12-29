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

    reg  [1:0]  rp, wp;
    wire [31:0] mem [0:3];

    assign full  = (level == 3'd4);
    assign empty = (level == 3'd0);
    assign head  = mem[rp];

    wire do_push = push && !full;
    wire do_pop  = pop && !empty;

    // each entry has its own clock gate: it is clocked only when written
    genvar i;
    generate
        for (i = 0; i < 4; i = i + 1) begin : g_ent
            localparam [1:0] IDX = i;
            wire g;
            reg [31:0] r;
            pe_icg u_g (.clk(clk), .en(do_push && wp == IDX), .gclk(g));
            always @(posedge g) r <= din;
            assign mem[i] = r;
        end
    endgenerate

    // pointers are clocked only when they can change
    wire pclk;
    pe_icg u_pg (.clk(clk), .en(!rst_n || clear || do_push || do_pop), .gclk(pclk));

    always @(posedge pclk) begin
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
