// Proved for pe_fifo, for every sequence of pushes, pops and clears:
// every word it accepts comes out exactly once, in order and unchanged.
// `pick` marks an arbitrary accepted word; the proof follows that word.
module fifo_props (
    input wire clk, input wire rst_n, input wire clear,
    input wire push, input wire [31:0] din, input wire pop, input wire pick
);
    wire [31:0] head, m0, m1, m2, m3;
    wire [2:0]  level;
    wire [1:0]  rp, wp;
    wire        full, empty;
    pe_fifo u (.clk(clk), .rst_n(rst_n), .clear(clear), .push(push), .din(din), .pop(pop),
               .head(head), .level(level), .full(full), .empty(empty), .rp(rp), .wp(wp),
               .\g_ent[0].r (m0), .\g_ent[1].r (m1), .\g_ent[2].r (m2), .\g_ent[3].r (m3));

    reg        seen = 0;         // reset has happened
    reg        tracked = 0;      // the picked word is inside
    reg [31:0] data;             // its value
    reg [1:0]  ahead;            // how many older words are inside
    wire       got = push && !full, gone = pop && !empty;
    wire [1:0] slot = rp + ahead;
    wire [31:0] stored = slot[1] ? (slot[0] ? m3 : m2) : (slot[0] ? m1 : m0);

    always @(posedge clk) begin
        if (!rst_n) seen <= 1;
        if (!rst_n || clear) tracked <= 0;
        else begin
            if (tracked && gone) begin
                if (ahead == 0) tracked <= 0;
                else ahead <= ahead - 2'd1;
            end
            if (got && pick && !tracked) begin
                tracked <= 1;
                data    <= din;
                ahead   <= level[1:0] - {1'b0, gone};
            end
        end
    end

    always @* if (seen) begin
        // the claims
        a_level:  assert (level <= 4);
        a_flags:  assert (full == (level == 4) && empty == (level == 0));
        if (tracked && ahead == 0) a_data: assert (!empty && head == data);
        // what makes them inductive
        a_ptrs:   assert (wp == rp + level[1:0]);
        if (tracked) a_inside: assert ({1'b0, ahead} < level && stored == data);
    end
endmodule
