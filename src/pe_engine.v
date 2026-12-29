`default_nettype none

// One protocol engine: 32 x 16-bit instruction memory, X/Y/ISR/OSR, 4-deep TX
// and RX FIFOs, 16-bit clock divider, pin windows, side-set, WAIT timeout,
// event flags, sleep-on-WAIT and an 8-LUT helper. See docs/isa.md.
//
// Timing rule: one instruction per engine tick (every `div` clocks), plus its
// delay field in ticks, unless it stalls. With sleep enabled, a WAIT that has to
// wait puts the engine to sleep (divider frozen); it wakes and completes the
// WAIT on the first clock its condition is true, and the divider restarts.
module pe_engine (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        run,
    input  wire        restart,
    // host register bus, decoded to this engine
    input  wire [7:0]  addr,
    input  wire [31:0] wdata,
    input  wire        we,
    input  wire        re,
    output reg  [31:0] rdata,
    // pins
    input  wire [19:0] pins_in,
    output wire [19:0] pin_out,
    output wire [19:0] pin_oe,
    output wire [19:0] pin_mask,
    // event flags
    input  wire [7:0]  ev_flags,
    output wire [7:0]  ev_set,
    output wire [7:0]  ev_clr,
    // status
    output wire        active      // running and not asleep (for clock gating / power)
);

    // ------------------------------------------------------------------ config
    reg [15:0] cfg_div;
    reg [4:0]  wrap_bot, wrap_top, start_pc, jmp_src;
    reg        sleep_en;
    reg        in_right, out_right, autopush, autopull, side_pindir;
    reg [4:0]  push_th, pull_th;
    reg [1:0]  side_cnt;
    reg [4:0]  out_base, set_base, side_base, in_base;
    reg [5:0]  out_cnt;
    reg [2:0]  set_cnt;
    reg [19:0] mask;
    reg [15:0] tmo_limit;

    wire [511:0] imem_q;   // 32 x 16-bit instruction memory (latch SCM, see pe_icg.v)

    // ------------------------------------------------------------------- state
    reg [4:0]  pc;
    reg [15:0] ir;         // fetch register: always imem[pc] when ir_valid
    reg        ir_valid;   // low for one clock after a computed jump (OUT/MOV PC)
    reg [31:0] x, y, isr, osr;
    reg [5:0]  isr_cnt, osr_cnt;
    reg [4:0]  dly;
    reg [15:0] divc;
    reg [15:0] tmoc;
    reg        tmo_flag;
    reg        tmo_sticky;   // a WAIT timed out since restart / last STATUS write
    reg        evt_wait;
    reg        sleeping;
    reg        stalled;
    reg [19:0] pout, poe;

    assign pin_mask = mask;

    // ------------------------------------------------------------------- FIFOs
    wire [31:0] tx_head, rx_head;
    wire [2:0]  tx_level, rx_level;
    wire        tx_full, tx_empty, rx_full, rx_empty;
    reg         tx_pop, rx_push;
    reg  [31:0] rx_din;

    wire exec;   // an instruction executes this clock (assigned below)
    wire host_tx_push = we && addr == 8'h2B;
    wire host_rx_pop  = re && addr == 8'h2C;

    pe_fifo u_txf (
        .clk(clk), .rst_n(rst_n), .clear(restart),
        .push(host_tx_push), .din(wdata), .pop(tx_pop && exec),
        .head(tx_head), .level(tx_level), .full(tx_full), .empty(tx_empty)
    );
    pe_fifo u_rxf (
        .clk(clk), .rst_n(rst_n), .clear(restart),
        .push(rx_push && exec), .din(rx_din), .pop(host_rx_pop),
        .head(rx_head), .level(rx_level), .full(rx_full), .empty(rx_empty)
    );

    // ------------------------------------------------------------------- ticks
    wire div_one = (cfg_div <= 16'd1);
    wire tick    = run && !sleeping && (div_one || divc == cfg_div - 16'd1);

    // ---------------------------------------------------------- pin windows
    /* verilator lint_off UNUSEDSIGNAL */
    wire [39:0] in_rot  = {pins_in, pins_in} >> in_base;
    wire [19:0] in_win  = in_rot[19:0];
    wire [39:0] dr_out  = {pout, pout} >> out_base;
    wire [39:0] dr_side = {pout, pout} >> side_base;

    /* verilator lint_on UNUSEDSIGNAL */
    // ------------------------------------------------------------- LUT helper
    wire [7:0]  lut_out;
    wire [19:0] lut_ovr_en, lut_ovr_val;
    wire [31:0] lut_rdata;

    pe_lut8 u_lut (
        .clk(clk), .rst_n(rst_n), .clear(restart), .tick(tick),
        .ext({dr_side[0], dr_out[0], in_win[5:0]}),
        .we(we && addr[7:4] == 4'h3), .addr(addr[3:0]), .wdata(wdata),
        .rdata(lut_rdata), .out(lut_out),
        .ovr_en(lut_ovr_en), .ovr_val(lut_ovr_val)
    );

    assign pin_out = (pout & ~lut_ovr_en) | (lut_ovr_val & lut_ovr_en);
    assign pin_oe  = poe;

    // ------------------------------------------------------------- decoding
    // The instruction comes from the fetch register, so the memory read is not
    // in series with execute. See "fetch" below for how ir is kept equal to
    // imem[pc].
    wire [15:0] ins = ir;
    wire [2:0]  op  = ins[15:13];
    wire [4:0]  ds  = ins[12:8];
    wire [1:0]  sc  = (side_cnt == 2'd3) ? 2'd2 : side_cnt;

    reg  [1:0]  side_v;
    reg  [4:0]  delay_v;
    always @* begin
        case (sc)
            2'd1:    begin side_v = {1'b0, ds[4]}; delay_v = {1'b0, ds[3:0]}; end
            2'd2:    begin side_v = ds[4:3];       delay_v = {2'b00, ds[2:0]}; end
            default: begin side_v = 2'b00;         delay_v = ds; end
        endcase
    end

    wire [5:0] nbits   = (ins[4:0] == 5'd0) ? 6'd32 : {1'b0, ins[4:0]};
    wire [5:0] push_thr = (push_th == 5'd0) ? 6'd32 : {1'b0, push_th};
    wire [5:0] pull_thr = (pull_th == 5'd0) ? 6'd32 : {1'b0, pull_th};

    wire [31:0] status = {3'd0, pc, 3'd0, tmo_sticky, sleeping, tmo_flag, stalled, run,
                          3'd0, rx_empty, rx_full, rx_level,
                          3'd0, tx_empty, tx_full, tx_level};

    wire [31:0] jvec = {ev_flags[3:0], lut_out, pins_in};
    wire        jmp_pin_v = jvec[jmp_src];

    // WAIT condition (also used to wake from sleep)
    wire [31:0] gpio32 = {12'd0, pins_in};
    wire [31:0] win32  = {12'd0, in_win};
    reg         wait_src_v;
    always @* begin
        case (ins[6:5])
            2'd0:    wait_src_v = gpio32[ins[4:0]];
            2'd1:    wait_src_v = win32[ins[4:0]];
            2'd2:    wait_src_v = ev_flags[ins[2:0]];
            default: wait_src_v = lut_out[ins[2:0]];
        endcase
    end
    wire wait_ok = (wait_src_v == ins[7]);
    wire is_wait = (op == 3'd1);

    // mask with the low n bits set (n = 0..32)
    function [31:0] lomask(input [5:0] n);
        lomask = ~(32'hFFFF_FFFF << n);
    endfunction

    /* verilator lint_off UNUSEDSIGNAL */
    function [19:0] rotl20(input [19:0] v, input [4:0] b);
        reg [39:0] t;
        begin
            t = {v, v} << b;
            rotl20 = t[39:20];
        end
    endfunction

    function [31:0] rev32(input [31:0] v);
        integer k;
        begin
            for (k = 0; k < 32; k = k + 1) rev32[k] = v[31 - k];
        end
    endfunction


    function [5:0] min6(input [5:0] a, input [5:0] b);
        min6 = (a < b) ? a : b;
    endfunction

    // saturating shift-count add: min(a + b, 32)
    function [5:0] cnt_add(input [5:0] a, input [5:0] b);
        reg [6:0] t;
        begin
            t = {1'b0, a} + {1'b0, b};
            cnt_add = (t > 7'd32) ? 6'd32 : t[5:0];
        end
    endfunction

    /* verilator lint_on UNUSEDSIGNAL */
    // ----------------------------------------------------------- execute (comb)
    reg        stall;
    reg [4:0]  pc_n;
    reg [31:0] x_n, y_n, isr_n, osr_n;
    reg [5:0]  isr_cnt_n, osr_cnt_n;
    reg [19:0] pout_n, poe_n;
    reg [15:0] tmoc_n;
    reg        tmo_flag_n, evt_wait_n, sleep_n;
    reg        tmo_wr;
    reg        pw_en, pw_dirs;
    reg [19:0] pw_data;
    reg [4:0]  pw_base;
    reg [5:0]  pw_n;
    reg [7:0]  evs, evc;
    reg [15:0] tmo_wr_v;

    reg  [19:0] pw_mask, pw_val;
    /* verilator lint_off UNUSEDSIGNAL */
    reg  [31:0] pw_lo;
    /* verilator lint_on UNUSEDSIGNAL */
    wire [19:0] side_mask = rotl20({18'd0, sc[1], |sc}, side_base);
    wire [19:0] side_val  = rotl20({18'd0, side_v}, side_base);

    wire [4:0] pc_adv = (pc == wrap_top) ? wrap_bot : pc + 5'd1;

    // where the next PC comes from, which tells the fetch register what to load
    localparam [1:0] PS_ADV = 2'd0, PS_JMP = 2'd1, PS_COMP = 2'd2, PS_HOLD = 2'd3;
    reg [1:0]  pc_sel;

    reg [31:0] src_v, mov_v, shf, odata, osrc;
    reg [5:0]  csum, ocnt;
    reg        jcond, refill;

    always @* begin
        stall      = 1'b0;
        pc_n       = pc_adv;
        pc_sel     = PS_ADV;
        x_n        = x;
        y_n        = y;
        isr_n      = isr;
        osr_n      = osr;
        isr_cnt_n  = isr_cnt;
        osr_cnt_n  = osr_cnt;
        pout_n     = pout;
        poe_n      = poe;
        tmoc_n     = tmoc;
        tmo_flag_n = tmo_flag;
        evt_wait_n = evt_wait;
        sleep_n    = 1'b0;
        tmo_wr     = 1'b0;
        pw_en      = 1'b0;
        pw_dirs    = 1'b0;
        pw_data    = 20'd0;
        pw_base    = out_base;
        pw_n       = 6'd0;
        tmo_wr_v   = tmo_limit;
        tx_pop     = 1'b0;
        rx_push    = 1'b0;
        rx_din     = isr;
        evs     = 8'd0;
        evc     = 8'd0;
        src_v      = 32'd0;
        mov_v      = 32'd0;
        shf        = 32'd0;
        odata      = 32'd0;
        osrc       = osr;
        csum       = 6'd0;
        ocnt       = 6'd0;
        jcond      = 1'b0;
        refill     = 1'b0;

        case (op)
            // JMP cond, addr
            3'd0: begin
                case (ins[7:5])
                    3'd0: jcond = 1'b1;
                    3'd1: jcond = (x == 32'd0);
                    3'd2: begin jcond = (x != 32'd0); x_n = x - 32'd1; end
                    3'd3: jcond = (y == 32'd0);
                    3'd4: begin jcond = (y != 32'd0); y_n = y - 32'd1; end
                    3'd5: jcond = jmp_pin_v;
                    3'd6: jcond = (osr_cnt < pull_thr);
                    default: jcond = tmo_flag;
                endcase
                if (jcond) begin pc_n = ins[4:0]; pc_sel = PS_JMP; end
            end

            // WAIT pol, src, idx  (ends early on timeout)
            3'd1: begin
                if (wait_ok) begin
                    tmo_flag_n = 1'b0;
                    tmoc_n     = 16'd0;
                    if (ins[6:5] == 2'd2 && ins[4]) evc[ins[2:0]] = 1'b1;
                end else if (tmo_limit != 16'd0 && tmoc == tmo_limit - 16'd1) begin
                    tmo_flag_n = 1'b1;
                    tmoc_n     = 16'd0;
                end else begin
                    stall   = 1'b1;
                    tmoc_n  = tmoc + 16'd1;
                    sleep_n = sleep_en && (tmo_limit == 16'd0);
                end
            end

            // IN src, n
            3'd2: begin
                case (ins[7:5])
                    3'd0: src_v = {12'd0, in_win};
                    3'd1: src_v = x;
                    3'd2: src_v = y;
                    3'd4: src_v = {24'd0, lut_out};
                    3'd5: src_v = {24'd0, ev_flags};
                    3'd6: src_v = isr;
                    3'd7: src_v = osr;
                    default: src_v = 32'd0;
                endcase
                if (in_right)
                    shf = (nbits == 6'd32) ? src_v : ((isr >> nbits) | (src_v << (6'd32 - nbits)));
                else
                    shf = (isr << nbits) | (src_v & lomask(nbits));
                csum = cnt_add(isr_cnt, nbits);
                if (autopush && csum >= push_thr) begin
                    if (rx_full) stall = 1'b1;
                    else begin
                        rx_push   = 1'b1;
                        rx_din    = shf;
                        isr_n     = 32'd0;
                        isr_cnt_n = 6'd0;
                    end
                end else begin
                    isr_n     = shf;
                    isr_cnt_n = csum;
                end
            end

            // OUT dst, n
            3'd3: begin
                refill = autopull && (osr_cnt >= pull_thr);
                osrc   = refill ? tx_head : osr;
                ocnt   = refill ? 6'd0 : osr_cnt;
                if (refill && tx_empty) begin
                    stall = 1'b1;
                end else begin
                    tx_pop = refill;
                    if (out_right) begin
                        odata = osrc & lomask(nbits);
                        osr_n = (nbits == 6'd32) ? 32'd0 : (osrc >> nbits);
                    end else begin
                        odata = osrc >> (6'd32 - nbits);
                        osr_n = osrc << nbits;
                    end
                    osr_cnt_n = cnt_add(ocnt, nbits);
                    case (ins[7:5])
                        3'd0: begin pw_en = 1'b1; pw_data = odata[19:0]; pw_n = min6(nbits, out_cnt); end
                        3'd1: x_n = odata;
                        3'd2: y_n = odata;
                        3'd4: begin pw_en = 1'b1; pw_dirs = 1'b1; pw_data = odata[19:0]; pw_n = min6(nbits, out_cnt); end
                        3'd5: begin pc_n = odata[4:0]; pc_sel = PS_COMP; end
                        3'd6: begin isr_n = odata; isr_cnt_n = nbits; end
                        default: ;
                    endcase
                end
            end

            // PUSH / PULL
            3'd4: begin
                if (!ins[7]) begin // PUSH [iffull] [block]
                    if (ins[6] && isr_cnt < push_thr) begin
                        // not full enough: no-op
                    end else if (rx_full) begin
                        if (ins[5]) stall = 1'b1;
                        else begin isr_n = 32'd0; isr_cnt_n = 6'd0; end
                    end else begin
                        rx_push   = 1'b1;
                        rx_din    = isr;
                        isr_n     = 32'd0;
                        isr_cnt_n = 6'd0;
                    end
                end else begin     // PULL [ifempty] [block]
                    if (ins[6] && osr_cnt < pull_thr) begin
                        // still has data: no-op
                    end else if (tx_empty) begin
                        if (ins[5]) stall = 1'b1;
                        else begin osr_n = x; osr_cnt_n = 6'd0; end
                    end else begin
                        tx_pop    = 1'b1;
                        osr_n     = tx_head;
                        osr_cnt_n = 6'd0;
                    end
                end
            end

            // MOV dst, op, src
            3'd5: begin
                case (ins[2:0])
                    3'd0: src_v = {12'd0, in_win};
                    3'd1: src_v = x;
                    3'd2: src_v = y;
                    3'd4: src_v = {24'd0, lut_out};
                    3'd5: src_v = status;
                    3'd6: src_v = isr;
                    3'd7: src_v = osr;
                    default: src_v = 32'd0;
                endcase
                case (ins[4:3])
                    2'd1:    mov_v = ~src_v;
                    2'd2:    mov_v = rev32(src_v);
                    2'd3:    mov_v = src_v + 32'd1;
                    default: mov_v = src_v;
                endcase
                case (ins[7:5])
                    3'd0: begin pw_en = 1'b1; pw_data = mov_v[19:0]; pw_n = out_cnt; end
                    3'd1: x_n = mov_v;
                    3'd2: y_n = mov_v;
                    3'd3: begin pw_en = 1'b1; pw_dirs = 1'b1; pw_data = mov_v[19:0]; pw_n = out_cnt; end
                    3'd4: begin tmo_wr = 1'b1; tmo_wr_v = mov_v[15:0]; end
                    3'd5: begin pc_n = mov_v[4:0]; pc_sel = PS_COMP; end
                    3'd6: begin isr_n = mov_v; isr_cnt_n = 6'd0; end
                    default: begin osr_n = mov_v; osr_cnt_n = 6'd0; end
                endcase
            end

            // EVT op, idx
            3'd6: begin
                case (ins[7:6])
                    2'd0: evs[ins[2:0]] = 1'b1;
                    2'd1: evc[ins[2:0]] = 1'b1;
                    2'd2: begin // set, then wait until someone clears it
                        if (!evt_wait) begin
                            evs[ins[2:0]] = 1'b1;
                            evt_wait_n = 1'b1;
                            stall = 1'b1;
                        end else if (ev_flags[ins[2:0]]) begin
                            stall = 1'b1;
                        end else begin
                            evt_wait_n = 1'b0;
                        end
                    end
                    default: begin // wait until set, then clear it
                        if (ev_flags[ins[2:0]]) evc[ins[2:0]] = 1'b1;
                        else stall = 1'b1;
                    end
                endcase
            end

            // SET dst, imm5
            default: begin
                case (ins[7:5])
                    3'd0: begin pw_en = 1'b1; pw_data = {15'd0, ins[4:0]}; pw_base = set_base; pw_n = {3'd0, set_cnt}; end
                    3'd1: x_n = {27'd0, ins[4:0]};
                    3'd2: y_n = {27'd0, ins[4:0]};
                    3'd4: begin pw_en = 1'b1; pw_dirs = 1'b1; pw_data = {15'd0, ins[4:0]}; pw_base = set_base; pw_n = {3'd0, set_cnt}; end
                    default: ;
                endcase
            end
        endcase

        // a stalled instruction only applies side-set and bookkeeping
        if (stall) begin
            pc_n = pc; pc_sel = PS_HOLD; x_n = x; y_n = y; isr_n = isr; osr_n = osr;
            isr_cnt_n = isr_cnt; osr_cnt_n = osr_cnt;
            tx_pop = 1'b0; rx_push = 1'b0; tmo_wr = 1'b0;
        end

        // one shared pin-window write unit (OUT/MOV/SET to pins or pindirs);
        // stalled instructions never write pins
        pw_lo   = lomask(pw_n);
        pw_mask = rotl20(pw_lo[19:0], pw_base);
        pw_val  = rotl20(pw_data, pw_base);
        if (pw_en && !stall) begin
            if (pw_dirs) poe_n  = (poe  & ~pw_mask) | (pw_val & pw_mask);
            else         pout_n = (pout & ~pw_mask) | (pw_val & pw_mask);
        end

        // side-set: applied whenever the instruction executes (even if it
        // stalls) and wins over the instruction's own pin write
        if (sc != 2'd0) begin
            if (side_pindir) poe_n  = (poe_n  & ~side_mask) | (side_val & side_mask);
            else             pout_n = (pout_n & ~side_mask) | (side_val & side_mask);
        end
    end

    // exec: normal tick with no delay pending, or the wake clock of a sleeping WAIT,
    // except in the one-clock fetch bubble after a computed jump
    wire wake = sleeping && is_wait && wait_ok;
    assign exec = ((tick && dly == 5'd0) || wake) && ir_valid;

    // ------------------------------------------------------------------ fetch
    // Two read ports prefetch both possible next instructions while the current
    // one executes: the next sequential one (port A, at pc_adv) and the jump
    // target (port B, at ir[4:0]). Port B also serves restart (start_pc) and the
    // refetch after a computed jump (pc). A host write to the word being fetched
    // is forwarded, so the fetch register sees it on the same clock as the
    // memory does.
    wire        imem_we = we && addr[7:5] == 3'd0;
    wire [4:0]  fa_addr = pc_adv;
    wire [4:0]  fb_addr = restart ? start_pc : (ir_valid ? ir[4:0] : pc);
    wire [15:0] fa_q    = imem_q[{fa_addr, 4'b0000} +: 16];
    wire [15:0] fb_q    = imem_q[{fb_addr, 4'b0000} +: 16];
    wire [15:0] fa      = (imem_we && addr[4:0] == fa_addr) ? wdata[15:0] : fa_q;
    wire [15:0] fb      = (imem_we && addr[4:0] == fb_addr) ? wdata[15:0] : fb_q;
    wire [15:0] fh      = (imem_we && addr[4:0] == pc)      ? wdata[15:0] : ir;

    // gate side effects that leave the engine
    assign ev_set = exec ? evs : 8'd0;
    assign ev_clr = exec ? evc : 8'd0;

    assign active = run && !sleeping;

    // --------------------------------------------------------------- sequential
    pe_scm #(.W(16), .D(32), .AW(5)) u_imem (
        .clk(clk), .rst_n(rst_n), .we(we && addr[7:5] == 3'd0),
        .waddr(addr[4:0]), .wdata(wdata[15:0]), .q(imem_q)
    );

    // Divider and sleep flag: on their own clock gate, which stays on while the
    // divider counts and goes off while the engine is stopped (divc already 0)
    // or asleep. The wake condition reaches it through `exec`.
    wire aux_en = !rst_n || restart || exec || (run && !sleeping) || (divc != 16'd0) || (!run && sleeping);
    wire aux_clk;
    pe_icg u_auxg (.clk(clk), .en(aux_en), .gclk(aux_clk));

    always @(posedge aux_clk) begin
        if (!rst_n) begin
            divc     <= 16'd0;
            sleeping <= 1'b0;
        end else begin
            if (!run || restart || sleeping || tick)
                divc <= 16'd0;
            else
                divc <= divc + 16'd1;
            if (restart || !run) sleeping <= 1'b0;
            else if (exec)       sleeping <= sleep_n;
        end
    end

    // Everything else is clocked only on cycles where it can change: reset,
    // a host write, a restart, an executed instruction or a delay tick.
    wire core_en = !rst_n || we || restart || exec || (tick && dly != 5'd0) || !ir_valid;
    wire gclk;
    pe_icg u_cg (.clk(clk), .en(core_en), .gclk(gclk));

    always @(posedge gclk) begin
        if (!rst_n) begin
            cfg_div     <= 16'd1;
            wrap_bot    <= 5'd0;
            wrap_top    <= 5'd31;
            start_pc    <= 5'd0;
            jmp_src     <= 5'd0;
            sleep_en    <= 1'b0;
            in_right    <= 1'b0;
            out_right   <= 1'b0;
            autopush    <= 1'b0;
            autopull    <= 1'b0;
            push_th     <= 5'd0;
            pull_th     <= 5'd0;
            side_cnt    <= 2'd0;
            side_pindir <= 1'b0;
            out_base    <= 5'd0;
            out_cnt     <= 6'd0;
            set_base    <= 5'd0;
            set_cnt     <= 3'd0;
            side_base   <= 5'd0;
            in_base     <= 5'd0;
            mask        <= 20'd0;
            tmo_limit   <= 16'd0;
            pc          <= 5'd0;
            ir          <= 16'd0;   // the memory resets to zero too
            ir_valid    <= 1'b1;
            x           <= 32'd0;
            y           <= 32'd0;
            isr         <= 32'd0;
            osr         <= 32'd0;
            isr_cnt     <= 6'd0;
            osr_cnt     <= 6'd32;
            dly         <= 5'd0;
            tmoc        <= 16'd0;
            tmo_flag    <= 1'b0;
            tmo_sticky  <= 1'b0;
            evt_wait    <= 1'b0;
            stalled     <= 1'b0;
            pout        <= 20'd0;
            poe         <= 20'd0;
        end else begin
            // host writes (the engine's own writes below win on a clash)
            if (we) begin
                case (addr)
                    8'h20: cfg_div <= wdata[15:0];
                    8'h21: begin
                        wrap_bot <= wdata[4:0];
                        wrap_top <= wdata[12:8];
                        start_pc <= wdata[20:16];
                        jmp_src  <= wdata[28:24];
                        sleep_en <= wdata[31];
                    end
                    8'h22: begin
                        in_right    <= wdata[0];
                        out_right   <= wdata[1];
                        autopush    <= wdata[2];
                        autopull    <= wdata[3];
                        push_th     <= wdata[8:4];
                        pull_th     <= wdata[13:9];
                        side_cnt    <= wdata[15:14];
                        side_pindir <= wdata[16];
                    end
                    8'h23: begin
                        out_base  <= wdata[4:0];
                        out_cnt   <= wdata[10:5];
                        set_base  <= wdata[15:11];
                        set_cnt   <= wdata[18:16];
                        side_base <= wdata[23:19];
                        in_base   <= wdata[28:24];
                    end
                    8'h24: mask      <= wdata[19:0];
                    8'h25: tmo_limit <= wdata[15:0];
                    8'h26: x         <= wdata;
                    8'h27: y         <= wdata;
                    8'h2A: tmo_sticky <= 1'b0;
                    8'h2D: pout      <= wdata[19:0];
                    8'h2E: poe       <= wdata[19:0];
                    default: ;
                endcase
            end

            // fetch register (its own chain: the delay countdown below still
            // runs during a fetch bubble)
            if (restart || !ir_valid) begin
                ir       <= fb;
                ir_valid <= 1'b1;
            end else if (exec) begin
                case (pc_sel)
                    PS_ADV:  ir <= fa;
                    PS_JMP:  ir <= fb;
                    PS_HOLD: ir <= fh;
                    default: ir_valid <= 1'b0;   // computed jump: refetch next clock
                endcase
            end else begin
                ir <= fh;
            end

            if (restart) begin
                pc       <= start_pc;
                x        <= 32'd0;
                y        <= 32'd0;
                isr      <= 32'd0;
                osr      <= 32'd0;
                isr_cnt  <= 6'd0;
                osr_cnt  <= 6'd32;
                dly      <= 5'd0;
                tmoc     <= 16'd0;
                tmo_flag <= 1'b0;
                tmo_sticky <= 1'b0;
                evt_wait <= 1'b0;
                stalled  <= 1'b0;
            end else if (exec) begin
                pc       <= pc_n;
                x        <= x_n;
                y        <= y_n;
                isr      <= isr_n;
                osr      <= osr_n;
                isr_cnt  <= isr_cnt_n;
                osr_cnt  <= osr_cnt_n;
                pout     <= pout_n;
                poe      <= poe_n;
                tmoc     <= tmoc_n;
                tmo_flag <= tmo_flag_n;
                if (is_wait && tmo_flag_n && !stall) tmo_sticky <= 1'b1;
                evt_wait <= evt_wait_n;
                stalled  <= stall;
                dly      <= stall ? 5'd0 : delay_v;
                if (tmo_wr) tmo_limit <= tmo_wr_v;
            end else if (tick && dly != 5'd0) begin
                dly <= dly - 5'd1;
            end
        end
    end

    // ------------------------------------------------------------- host reads
    always @* begin
        rdata = 32'd0;
        case (addr)
            8'h20: rdata = {16'd0, cfg_div};
            8'h21: rdata = {sleep_en, 2'd0, jmp_src, 3'd0, start_pc, 3'd0, wrap_top, 3'd0, wrap_bot};
            8'h22: rdata = {15'd0, side_pindir, side_cnt, pull_th, push_th, autopull, autopush, out_right, in_right};
            8'h23: rdata = {3'd0, in_base, side_base, set_cnt, set_base, out_cnt, out_base};
            8'h24: rdata = {12'd0, mask};
            8'h25: rdata = {16'd0, tmo_limit};
            8'h26: rdata = x;
            8'h27: rdata = y;
            8'h28: rdata = isr;
            8'h29: rdata = osr;
            8'h2A: rdata = status;
            8'h2C: rdata = rx_empty ? 32'd0 : rx_head;
            8'h2D: rdata = {12'd0, pout};
            8'h2E: rdata = {12'd0, poe};
            8'h2F: rdata = {divc[7:0], 3'd0, dly, 2'd0, osr_cnt, 2'd0, isr_cnt};
            default: if (addr[7:4] == 4'h3) rdata = lut_rdata;
        endcase
    end

endmodule
