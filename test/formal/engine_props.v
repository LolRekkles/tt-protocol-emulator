// Proved for pe_engine with an arbitrary program, configuration, pin input and
// host traffic (the instruction memory is unconstrained, so this covers every
// program that can be loaded, not a sample of them).
module engine_props (
    input wire clk, input wire rst_n, input wire run, input wire restart,
    input wire [7:0] addr, input wire [31:0] wdata, input wire we, input wire re,
    input wire [19:0] pins_in, input wire [7:0] ev_flags
);
    wire [31:0] x, y, isr, osr;
    wire [19:0] pout, poe;
    wire [7:0]  ev_set, ev_clr;
    wire [5:0]  isr_cnt, osr_cnt;
    wire [4:0]  pc, dly;
    wire [2:0]  tx_level, rx_level;
    wire        exec, stall, tick, sleeping, is_wait, wait_ok, tx_pop, rx_push, tx_empty, rx_full;
    wire [1:0]  sc;
    pe_engine u (.clk(clk), .rst_n(rst_n), .run(run), .restart(restart), .addr(addr), .wdata(wdata),
                 .we(we), .re(re), .pins_in(pins_in), .ev_flags(ev_flags), .ev_set(ev_set), .ev_clr(ev_clr),
                 .x(x), .y(y), .isr(isr), .osr(osr), .pout(pout), .poe(poe), .isr_cnt(isr_cnt),
                 .osr_cnt(osr_cnt), .pc(pc), .dly(dly), .tx_level(tx_level), .rx_level(rx_level),
                 .exec(exec), .stall(stall), .tick(tick), .sleeping(sleeping), .is_wait(is_wait),
                 .wait_ok(wait_ok), .tx_pop(tx_pop), .rx_push(rx_push), .tx_empty(tx_empty),
                 .rx_full(rx_full), .sc(sc));

    reg seen = 0;                       // reset has happened
    reg p_ok = 0;                       // the previous clock was an ordinary one (no reset)
    reg p_exec, p_stall, p_restart, p_we, p_run, p_sleeping, p_wake, p_side;
    reg [127:0] p_data;
    reg [16:0]  p_ctl;
    reg [39:0]  p_pins;
    always @(posedge clk) begin
        if (!rst_n) seen <= 1;
        p_ok <= seen && rst_n;
        p_exec <= exec; p_stall <= stall; p_restart <= restart; p_we <= we; p_run <= run;
        p_sleeping <= sleeping; p_wake <= is_wait && wait_ok; p_side <= (sc != 0);
        p_data <= {x, y, isr, osr};
        p_ctl  <= {pc, isr_cnt, osr_cnt};
        p_pins <= {pout, poe};
    end

    always @* if (seen) begin
        // no program can lose or invent FIFO data: it never pushes into a full
        // FIFO or pops an empty one, whatever the host does at the same time
        a_push:    assert (!(exec && rx_push && rx_full));
        a_pop:     assert (!(exec && tx_pop && tx_empty));
        // the shift counters never leave 0..32
        a_isr_cnt: assert (isr_cnt <= 32);
        a_osr_cnt: assert (osr_cnt <= 32);
        // a sleeping engine always wakes on the very clock its condition is true
        if (sleeping && is_wait && wait_ok) a_wake: assert (exec);
        // events leave the engine only when an instruction executes
        if (!exec) a_events: assert (ev_set == 0 && ev_clr == 0);
    end
    always @* if (p_ok) begin
        // pins change only because an instruction executed or the host wrote them;
        // a stalled instruction can only apply its side-set
        if (!p_we && !p_exec) a_pins: assert ({pout, poe} == p_pins);
        if (!p_we && p_exec && p_stall && !p_side) a_pins_st: assert ({pout, poe} == p_pins);
        // a stopped engine executes nothing, and a stalled instruction changes
        // no register, so it can be retried for ever
        if (!p_we && !p_restart && (!p_exec || p_stall)) a_hold: assert ({x, y, isr, osr} == p_data && {pc, isr_cnt, osr_cnt} == p_ctl);
        if (p_sleeping && p_wake) a_woken: assert (!sleeping);
    end
endmodule
