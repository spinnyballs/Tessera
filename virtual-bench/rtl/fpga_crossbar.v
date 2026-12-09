`timescale 1ns/1ps

// ============================================================================
// Tessera Rev-1 Digital Zone 24-Pin FPGA Soft Crossbar (Phase 0.4)
//
// Target Package Lock (56 User IOs -> >=64-IO FPGA, e.g. Lattice iCE40HX4K-TQ144
// or Gowin GW1N-LV4QN88 / GW2A; rules out 48-pin iCE40UP5K-SG48):
//   - 2 IOs:  clk, rst_n
//   - 24 IOs: bay_drive[23:0]  (explicit SB_IO tristate pads, FPGA side of 100 Ohm)
//   - 24 IOs: tile_sense[23:0] (dedicated tile-side sense inputs past 100 Ohm)
//   - 6 IOs:  spi_sclk, spi_mosi, spi_miso, spi_cs_n, safe_tristate_n, fault_irq
//
// Modules:
//   1. fpga_crossbar_core : Purely digital loop-free crossbar + half-duplex +
//                           pulse-counted glitch + edge-blanked contention FSM +
//                           no-reset 1024x24 SB_RAM40_4K circular BRAM LA
//   2. fpga_crossbar_spi  : 6-pin RP2040 SPI Mode 0 slave + 2-FF CDC + atomic
//                           double-buffered shadow-to-active cfg_commit
//   3. fpga_crossbar      : Top-level 56-IO chip wrapper with 24x SB_IO primitives
// ============================================================================

module fpga_crossbar_core #(
    parameter integer N_PINS   = 24,
    parameter integer LA_DEPTH = 1024,
    parameter integer LA_AW    = 10
) (
    input  wire                  clk,
    input  wire                  rst_n,

    // Hardware safety kill (active low; synchronized + immediate OE gate)
    input  wire                  safe_tristate_n,

    // Split IOB interface (wired to explicit SB_IO cells in top wrapper)
    input  wire [N_PINS-1:0]     pin_in,
    output wire [N_PINS-1:0]     pin_out,
    output wire [N_PINS-1:0]     pin_oe,

    // Dedicated tile-side sense inputs (past 100 Ohm series protection resistors)
    input  wire [N_PINS-1:0]     tile_sense,

    // Active committed per-pin configuration (flat packed Verilog-2001 vectors)
    input  wire [N_PINS*5-1:0]   active_src_sel,
    input  wire [N_PINS-1:0]     active_pin_oe,
    input  wire [N_PINS-1:0]     active_half_duplex,
    input  wire [N_PINS*4-1:0]   active_glitch_cycles,
    input  wire                  cfg_commit_pulse,

    // Contention detector controls & per-pin Write-1-to-Clear (W1C)
    input  wire [3:0]            cfg_debounce_cycles,
    input  wire [3:0]            cfg_blank_cycles,
    input  wire                  fault_w1c_pulse,
    input  wire [N_PINS-1:0]     fault_w1c_mask,

    // Safety status & live synchronized tile sense
    output reg  [N_PINS-1:0]     contention_fault,
    output wire                  fault_irq,
    output wire                  safe_tristate_active,
    output wire [N_PINS-1:0]     sense_live,

    // Upgraded circular pre-trigger BRAM Logic Analyzer interface
    input  wire                  la_arm_pulse,
    input  wire [4:0]            la_trig_pin,
    input  wire                  la_trig_val,
    input  wire [2:0]            la_trig_mode,     // 0:level, 1:rise, 2:fall, 3:pattern, 4:fault
    input  wire [7:0]            la_prescale,
    input  wire [LA_AW-1:0]      la_pre_samples,
    input  wire [N_PINS-1:0]     la_trig_pat,
    input  wire [N_PINS-1:0]     la_trig_mask,
    input  wire [LA_AW-1:0]      la_rd_addr,
    output reg  [N_PINS-1:0]     la_rd_data,
    output wire                  la_armed,
    output wire                  la_capturing,
    output reg                   la_done,
    output reg  [LA_AW-1:0]      la_trig_addr
);

    localparam [4:0] SRC_CONST_0 = 5'd24;
    localparam [4:0] SRC_CONST_1 = 5'd25;

    localparam [1:0] LA_IDLE    = 2'd0;
    localparam [1:0] LA_PREFILL = 2'd1;
    localparam [1:0] LA_ARMED   = 2'd2;
    localparam [1:0] LA_POST    = 2'd3;

    // ------------------------------------------------------------------------
    // 1. 2-FF CDC Input Synchronizers (tile_sense & safe_tristate_n)
    // ------------------------------------------------------------------------
    reg [N_PINS-1:0] sense_sync1;
    reg [N_PINS-1:0] sense_sync2;
    reg              safe_n_sync1;
    reg              safe_n_sync2;

    // Keep pin_in referenced cleanly (available for diagnostics; sensing uses tile_sense)
    wire unused_pin_in = ^pin_in;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            sense_sync1  <= {N_PINS{1'b0}};
            sense_sync2  <= {N_PINS{1'b0}};
            safe_n_sync1 <= 1'b0;
            safe_n_sync2 <= 1'b0;
        end else begin
            sense_sync1  <= tile_sense;
            sense_sync2  <= sense_sync1;
            safe_n_sync1 <= safe_tristate_n;
            safe_n_sync2 <= safe_n_sync1;
        end
    end

    // Immediate async-assert / sync-deassert safety kill
    wire safe_allow = safe_tristate_n & safe_n_sync2;
    assign safe_tristate_active = ~safe_allow;
    assign sense_live = sense_sync2;
    assign fault_irq  = |contention_fault;

    // ------------------------------------------------------------------------
    // 2. Registered Loop-Free Crossbar + Half-Duplex + Pulse Glitch + Contention
    // ------------------------------------------------------------------------
    reg [N_PINS-1:0] pin_out_q;
    reg [N_PINS-1:0] pin_oe_q;
    reg [N_PINS-1:0] hd_driving;

    reg [2:0] hd_holdoff   [0:N_PINS-1];
    reg [3:0] glitch_cnt   [0:N_PINS-1];
    reg [3:0] blank_cnt    [0:N_PINS-1];
    reg [3:0] mismatch_cnt [0:N_PINS-1];

    // Combinational source mux & safety guards (feeds registered outputs -> 0 comb loops)
    wire [N_PINS-1:0] hd_partner_avail;
    genvar h;
    generate
        for (h = 0; h < N_PINS; h = h + 1) begin : gen_hd_avail
            assign hd_partner_avail[h] = (~sense_sync2[h]) & (~hd_driving[h]) & (hd_holdoff[h] == 3'd0);
        end
    endgenerate

    reg [N_PINS-1:0] src_val_comb;
    reg [N_PINS-1:0] src_is_valid_comb;
    reg [N_PINS-1:0] hd_req_drive_comb;

    wire [3:0] eff_debounce = (cfg_debounce_cycles == 4'd0) ? 4'd1 : cfg_debounce_cycles;
    wire [3:0] deb_reload   = eff_debounce - 4'd1;

    integer c;
    reg [4:0] c_sel;
    reg       c_self_loop;
    always @(*) begin
        for (c = 0; c < N_PINS; c = c + 1) begin
            c_sel = active_src_sel[c*5 +: 5];
            c_self_loop = (c_sel == c[4:0]);

            if (c_sel < N_PINS[4:0]) begin
                src_val_comb[c]      = sense_sync2[c_sel];
                src_is_valid_comb[c] = ~c_self_loop;
                hd_req_drive_comb[c] = active_half_duplex[c] & (~c_self_loop) & hd_partner_avail[c_sel];
            end else if (c_sel == SRC_CONST_0) begin
                src_val_comb[c]      = 1'b0;
                src_is_valid_comb[c] = 1'b1;
                hd_req_drive_comb[c] = 1'b0;
            end else if (c_sel == SRC_CONST_1) begin
                src_val_comb[c]      = 1'b1;
                src_is_valid_comb[c] = 1'b1;
                hd_req_drive_comb[c] = 1'b0;
            end else begin
                src_val_comb[c]      = 1'b0;
                src_is_valid_comb[c] = 1'b0;
                hd_req_drive_comb[c] = 1'b0;
            end
        end
    end

    assign pin_out = pin_out_q;
    assign pin_oe  = pin_oe_q & {N_PINS{safe_allow}} & ~contention_fault;

    integer i;
    reg       next_out_i;
    reg       next_oe_i;
    reg       glitch_active_i;
    reg [3:0] cfg_g_i;
    reg       fault_clr_i;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            pin_out_q        <= {N_PINS{1'b0}};
            pin_oe_q         <= {N_PINS{1'b0}};
            hd_driving       <= {N_PINS{1'b0}};
            contention_fault <= {N_PINS{1'b0}};
            for (i = 0; i < N_PINS; i = i + 1) begin
                hd_holdoff[i]   <= 3'd0;
                glitch_cnt[i]   <= 4'd0;
                blank_cnt[i]    <= 4'd0;
                mismatch_cnt[i] <= 4'd0;
            end
        end else begin
            for (i = 0; i < N_PINS; i = i + 1) begin
                cfg_g_i     = active_glitch_cycles[i*4 +: 4];
                fault_clr_i = fault_w1c_pulse && fault_w1c_mask[i];

                // 2a. Pulse-counted / continuous inline glitch counter (exact N cycles for 1..14)
                if (cfg_commit_pulse) begin
                    if (cfg_g_i == 4'd15) begin
                        glitch_cnt[i]   <= 4'd15;
                        glitch_active_i = 1'b1;
                    end else if (cfg_g_i != 4'd0) begin
                        glitch_cnt[i]   <= cfg_g_i - 4'd1;
                        glitch_active_i = 1'b1;
                    end else begin
                        glitch_cnt[i]   <= 4'd0;
                        glitch_active_i = 1'b0;
                    end
                end else if (glitch_cnt[i] == 4'd15) begin
                    glitch_active_i = 1'b1; // Continuous invert mode
                end else if (glitch_cnt[i] != 4'd0) begin
                    glitch_active_i = 1'b1;
                    glitch_cnt[i]   <= glitch_cnt[i] - 4'd1;
                end else begin
                    glitch_active_i = 1'b0;
                end

                // 2b. Compute next registered output & OE (guarded against OOB, self-loop, fault, safe kill)
                if (!safe_allow || !active_pin_oe[i] || !src_is_valid_comb[i] || (contention_fault[i] && !fault_clr_i)) begin
                    next_oe_i  = 1'b0;
                    next_out_i = 1'b0;
                    if (hd_driving[i]) begin
                        hd_driving[i] <= 1'b0;
                        hd_holdoff[i] <= 3'd4;
                    end else if (hd_holdoff[i] != 3'd0) begin
                        hd_holdoff[i] <= hd_holdoff[i] - 3'd1;
                    end
                end else if (active_half_duplex[i]) begin
                    if (hd_req_drive_comb[i]) begin
                        next_oe_i     = 1'b1;
                        next_out_i    = 1'b0 ^ glitch_active_i;
                        hd_driving[i] <= 1'b1;
                        hd_holdoff[i] <= 3'd0;
                    end else begin
                        next_oe_i  = 1'b0;
                        next_out_i = 1'b0;
                        if (hd_driving[i]) begin
                            hd_driving[i] <= 1'b0;
                            hd_holdoff[i] <= 3'd4;
                        end else if (hd_holdoff[i] != 3'd0) begin
                            hd_holdoff[i] <= hd_holdoff[i] - 3'd1;
                        end
                    end
                end else begin
                    next_oe_i     = 1'b1;
                    next_out_i    = src_val_comb[i] ^ glitch_active_i;
                    hd_driving[i] <= 1'b0;
                    if (hd_holdoff[i] != 3'd0) begin
                        hd_holdoff[i] <= hd_holdoff[i] - 3'd1;
                    end
                end

                pin_oe_q[i]  <= next_oe_i;
                pin_out_q[i] <= next_out_i;

                // 2c. Per-pin W1C fault clear + edge-blanked programmable contention detector (count-down)
                if (fault_clr_i) begin
                    contention_fault[i] <= 1'b0;
                    mismatch_cnt[i]     <= deb_reload;
                    blank_cnt[i]        <= cfg_blank_cycles;
                end else if (!next_oe_i) begin
                    mismatch_cnt[i] <= deb_reload;
                    blank_cnt[i]    <= cfg_blank_cycles;
                end else if (!pin_oe_q[i] || (next_out_i != pin_out_q[i])) begin
                    // Edge or OE assertion: blank contention checks across 2-FF sync + RC slew
                    blank_cnt[i]    <= cfg_blank_cycles;
                    mismatch_cnt[i] <= deb_reload;
                end else if (blank_cnt[i] != 4'd0) begin
                    blank_cnt[i]    <= blank_cnt[i] - 4'd1;
                    mismatch_cnt[i] <= deb_reload;
                end else if (sense_sync2[i] != pin_out_q[i]) begin
                    if (mismatch_cnt[i] == 4'd0) begin
                        contention_fault[i] <= 1'b1;
                        pin_oe_q[i]         <= 1'b0;
                        mismatch_cnt[i]     <= deb_reload;
                    end else begin
                        mismatch_cnt[i] <= mismatch_cnt[i] - 4'd1;
                    end
                end else begin
                    mismatch_cnt[i] <= deb_reload;
                end
            end
        end
    end

    // ------------------------------------------------------------------------
    // 3. Upgraded Triggered Circular Pre-Trigger BRAM Logic Analyzer (1024x24)
    // ------------------------------------------------------------------------
    reg [1:0]        la_state;
    reg [7:0]        la_prescale_cnt;
    reg [LA_AW-1:0]  la_wr_ptr;
    reg [LA_AW-1:0]  la_prefill_cnt;
    reg [LA_AW-1:0]  la_post_cnt;
    reg [N_PINS-1:0] la_prev_sample;

    wire la_sample_tick = (la_prescale_cnt == la_prescale);
    wire [4:0] la_pin_safe = (la_trig_pin < N_PINS[4:0]) ? la_trig_pin : 5'd0;
    wire la_pin_cur  = sense_sync2[la_pin_safe];
    wire la_pin_prev = la_prev_sample[la_pin_safe];

    reg la_trig_hit;
    always @(*) begin
        case (la_trig_mode)
            3'd0:    la_trig_hit = (la_pin_cur == la_trig_val);
            3'd1:    la_trig_hit = (~la_pin_prev) & la_pin_cur;
            3'd2:    la_trig_hit = la_pin_prev & (~la_pin_cur);
            3'd3:    la_trig_hit = ((sense_sync2 & la_trig_mask) == (la_trig_pat & la_trig_mask));
            3'd4:    la_trig_hit = (|contention_fault);
            default: la_trig_hit = 1'b0;
        endcase
    end

    wire la_mem_we = la_sample_tick && (
        (la_state == LA_PREFILL) ||
        (la_state == LA_ARMED) ||
        (la_state == LA_POST)
    );
    wire [LA_AW-1:0]  la_mem_waddr = la_wr_ptr;
    wire [N_PINS-1:0] la_mem_wdata = sense_sync2;

    assign la_armed     = (la_state == LA_PREFILL) || (la_state == LA_ARMED);
    assign la_capturing = (la_state == LA_POST);

    // Pure single-write / single-read synchronous BRAM with NO reset (infers 6x SB_RAM40_4K)
    reg [N_PINS-1:0] la_mem [0:LA_DEPTH-1];
    always @(posedge clk) begin
        if (la_mem_we) begin
            la_mem[la_mem_waddr] <= la_mem_wdata;
        end
        la_rd_data <= la_mem[la_rd_addr];
    end

    localparam [LA_AW-1:0] LA_MAX_ADDR = LA_DEPTH - 1;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            la_state        <= LA_IDLE;
            la_prescale_cnt <= 8'd0;
            la_wr_ptr       <= {LA_AW{1'b0}};
            la_prefill_cnt  <= {LA_AW{1'b0}};
            la_post_cnt     <= {LA_AW{1'b0}};
            la_prev_sample  <= {N_PINS{1'b0}};
            la_done         <= 1'b0;
            la_trig_addr    <= {LA_AW{1'b0}};
        end else if (la_arm_pulse) begin
            la_prescale_cnt <= 8'd0;
            la_wr_ptr       <= {LA_AW{1'b0}};
            la_prefill_cnt  <= {LA_AW{1'b0}};
            la_post_cnt     <= {LA_AW{1'b0}};
            la_prev_sample  <= sense_sync2;
            la_done         <= 1'b0;
            la_trig_addr    <= {LA_AW{1'b0}};
            if (la_pre_samples == {LA_AW{1'b0}}) begin
                la_state <= LA_ARMED;
            end else begin
                la_state <= LA_PREFILL;
            end
        end else if (la_state != LA_IDLE) begin
            if (la_sample_tick) begin
                la_prescale_cnt <= 8'd0;
                la_prev_sample  <= sense_sync2;
                la_wr_ptr       <= la_wr_ptr + {{(LA_AW-1){1'b0}}, 1'b1};

                case (la_state)
                    LA_PREFILL: begin
                        if (la_prefill_cnt + {{(LA_AW-1){1'b0}}, 1'b1} >= la_pre_samples) begin
                            la_state <= LA_ARMED;
                        end else begin
                            la_prefill_cnt <= la_prefill_cnt + {{(LA_AW-1){1'b0}}, 1'b1};
                        end
                    end

                    LA_ARMED: begin
                        if (la_trig_hit) begin
                            la_trig_addr <= la_wr_ptr;
                            if (la_pre_samples >= LA_MAX_ADDR) begin
                                la_state <= LA_IDLE;
                                la_done  <= 1'b1;
                            end else begin
                                la_post_cnt <= LA_MAX_ADDR - la_pre_samples;
                                la_state    <= LA_POST;
                            end
                        end
                    end

                    LA_POST: begin
                        if (la_post_cnt <= {{(LA_AW-1){1'b0}}, 1'b1}) begin
                            la_state <= LA_IDLE;
                            la_done  <= 1'b1;
                        end else begin
                            la_post_cnt <= la_post_cnt - {{(LA_AW-1){1'b0}}, 1'b1};
                        end
                    end

                    default: begin
                        la_state <= LA_IDLE;
                    end
                endcase
            end else begin
                la_prescale_cnt <= la_prescale_cnt + 8'd1;
            end
        end
    end

endmodule


// ============================================================================
// 6-Pin RP2040 SPI Mode 0 Slave + 2-FF CDC + Double-Buffered Register File
//
// Frame format (32-bit MSB-first, CPOL=0, CPHA=0):
//   [31]    : R/W (1 = Write, 0 = Read)
//   [30:24] : 7-bit register address
//   [23:0]  : 24-bit write payload (MOSI) / read response (MISO)
//
// Register Map:
//   0x00..0x17 : Shadow PIN_CFG[pin]
//                  [4:0]  src_sel (0..23=pin, 24=const0, 25=const1, >=26 OOB)
//                  [5]    pin_oe
//                  [6]    half_duplex (SWDIO / 1-Wire turnaround mode)
//                  [10:7] glitch_cycles (0=off, 1..14=N-cycle pulse, 15=continuous)
//   0x20       : CTRL_COMMIT ([0]=atomic cfg_commit, [1]=la_arm, [2]=clear_oob_err)
//   0x21       : SAFETY_CFG  ([3:0]=debounce_cycles, [7:4]=blank_cycles)
//   0x22       : FAULT_W1C   (R: contention_fault[23:0], W: per-pin W1C mask)
//   0x23       : STATUS      (R: {la_trig_addr[9:0], oob, irq, safe, done, cap, armed})
//   0x24       : LA_TRIG_CFG ([4:0]=pin, [5]=val, [8:6]=mode, [16:9]=prescale)
//   0x25       : LA_PRE_TRIG ([9:0]=pre_samples)
//   0x26       : LA_TRIG_PAT ([23:0]=pattern)
//   0x27       : LA_TRIG_MASK([23:0]=mask)
//   0x28       : LA_RD_ADDR  ([9:0]=BRAM read address)
//   0x29       : LA_RD_DATA  (R: 24-bit BRAM word + auto-increment LA_RD_ADDR)
//   0x2A       : PIN_SENSE   (R: live synchronized tile_sense[23:0])
// ============================================================================

module fpga_crossbar_spi #(
    parameter integer N_PINS = 24,
    parameter integer LA_AW  = 10
) (
    input  wire                  clk,
    input  wire                  rst_n,

    // SPI Mode 0 slave pins (oversampled via 2-FF CDC into clk; SCLK <= clk/8: ~6 MHz at the 48 MHz Rev-1 clock, P0.7 PnR gate)
    input  wire                  spi_sclk,
    input  wire                  spi_mosi,
    output reg                   spi_miso,
    input  wire                  spi_cs_n,

    // Active committed pin configuration -> core
    output reg  [N_PINS*5-1:0]   active_src_sel,
    output reg  [N_PINS-1:0]     active_pin_oe,
    output reg  [N_PINS-1:0]     active_half_duplex,
    output reg  [N_PINS*4-1:0]   active_glitch_cycles,
    output reg                   cfg_commit_pulse,

    // Safety & W1C controls -> core
    output reg  [3:0]            cfg_debounce_cycles,
    output reg  [3:0]            cfg_blank_cycles,
    output reg                   fault_w1c_pulse,
    output reg  [N_PINS-1:0]     fault_w1c_mask,

    // Live core status inputs
    input  wire [N_PINS-1:0]     contention_fault,
    input  wire                  fault_irq,
    input  wire                  safe_tristate_active,
    input  wire [N_PINS-1:0]     sense_live,

    // Logic Analyzer controls -> core
    output reg                   la_arm_pulse,
    output reg  [4:0]            la_trig_pin,
    output reg                   la_trig_val,
    output reg  [2:0]            la_trig_mode,
    output reg  [7:0]            la_prescale,
    output reg  [LA_AW-1:0]      la_pre_samples,
    output reg  [N_PINS-1:0]     la_trig_pat,
    output reg  [N_PINS-1:0]     la_trig_mask,
    output reg  [LA_AW-1:0]      la_rd_addr,
    input  wire [N_PINS-1:0]     la_rd_data,
    input  wire                  la_armed,
    input  wire                  la_capturing,
    input  wire                  la_done,
    input  wire [LA_AW-1:0]      la_trig_addr
);

    localparam [4:0] MAX_VALID_SRC = 5'd25; // 0..23 pins + 24 const0 + 25 const1

    // 2-FF CDC synchronizers on SPI inputs
    reg sclk_s1, sclk_s2, sclk_s3;
    reg mosi_s1, mosi_s2;
    reg cs_n_s1, cs_n_s2;

    wire sclk_rise = sclk_s2 & ~sclk_s3;
    wire sclk_fall = ~sclk_s2 & sclk_s3;

    // Shadow register bank (written over SPI, copied atomically on cfg_commit)
    reg [N_PINS*5-1:0] shadow_src_sel;
    reg [N_PINS-1:0]   shadow_pin_oe;
    reg [N_PINS-1:0]   shadow_half_duplex;
    reg [N_PINS*4-1:0] shadow_glitch_cycles;
    reg                cfg_oob_err;

    // SPI shift registers
    reg [5:0]  bit_cnt;
    reg [31:0] rx_shift;
    reg [23:0] tx_shift;
    reg        spi_rw;
    reg [6:0]  spi_addr;

    // Readback mux (constant-offset decode avoids barrel shifters on iCE40)
    integer r_idx;
    reg [23:0] rdata_mux;
    always @(*) begin
        rdata_mux = 24'd0;
        if (spi_addr < N_PINS[6:0]) begin
            for (r_idx = 0; r_idx < N_PINS; r_idx = r_idx + 1) begin
                if (spi_addr[4:0] == r_idx[4:0]) begin
                    rdata_mux = {
                        13'd0,
                        shadow_glitch_cycles[r_idx*4 +: 4],
                        shadow_half_duplex[r_idx],
                        shadow_pin_oe[r_idx],
                        shadow_src_sel[r_idx*5 +: 5]
                    };
                end
            end
        end else begin
            case (spi_addr)
                7'h21:   rdata_mux = {16'd0, cfg_blank_cycles, cfg_debounce_cycles};
                7'h22:   rdata_mux = contention_fault;
                7'h23:   rdata_mux = {8'd0, la_trig_addr, cfg_oob_err, fault_irq, safe_tristate_active, la_done, la_capturing, la_armed};
                7'h24:   rdata_mux = {7'd0, la_prescale, la_trig_mode, la_trig_val, la_trig_pin};
                7'h25:   rdata_mux = {{(24-LA_AW){1'b0}}, la_pre_samples};
                7'h26:   rdata_mux = la_trig_pat;
                7'h27:   rdata_mux = la_trig_mask;
                7'h28:   rdata_mux = {{(24-LA_AW){1'b0}}, la_rd_addr};
                7'h29:   rdata_mux = la_rd_data;
                7'h2A:   rdata_mux = sense_live;
                default: rdata_mux = 24'd0;
            endcase
        end
    end

    reg [23:0] wdata_full;
    reg [4:0]  pin_idx_w;
    integer    w_idx;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            sclk_s1 <= 1'b0; sclk_s2 <= 1'b0; sclk_s3 <= 1'b0;
            mosi_s1 <= 1'b0; mosi_s2 <= 1'b0;
            cs_n_s1 <= 1'b1; cs_n_s2 <= 1'b1;

            bit_cnt  <= 6'd0;
            rx_shift <= 32'd0;
            tx_shift <= 24'd0;
            spi_rw   <= 1'b0;
            spi_addr <= 7'd0;
            spi_miso <= 1'b0;

            shadow_src_sel       <= {(N_PINS*5){1'b0}};
            shadow_pin_oe        <= {N_PINS{1'b0}};
            shadow_half_duplex   <= {N_PINS{1'b0}};
            shadow_glitch_cycles <= {(N_PINS*4){1'b0}};

            active_src_sel       <= {(N_PINS*5){1'b0}};
            active_pin_oe        <= {N_PINS{1'b0}};
            active_half_duplex   <= {N_PINS{1'b0}};
            active_glitch_cycles <= {(N_PINS*4){1'b0}};

            cfg_commit_pulse     <= 1'b0;
            cfg_debounce_cycles  <= 4'd3;
            cfg_blank_cycles     <= 4'd3;
            fault_w1c_pulse      <= 1'b0;
            fault_w1c_mask       <= {N_PINS{1'b0}};
            cfg_oob_err          <= 1'b0;

            la_arm_pulse   <= 1'b0;
            la_trig_pin    <= 5'd0;
            la_trig_val    <= 1'b0;
            la_trig_mode   <= 3'd0;
            la_prescale    <= 8'd0;
            la_pre_samples <= {LA_AW{1'b0}};
            la_trig_pat    <= {N_PINS{1'b0}};
            la_trig_mask   <= {N_PINS{1'b0}};
            la_rd_addr     <= {LA_AW{1'b0}};
        end else begin
            // CDC sampling
            sclk_s1 <= spi_sclk;
            sclk_s2 <= sclk_s1;
            sclk_s3 <= sclk_s2;
            mosi_s1 <= spi_mosi;
            mosi_s2 <= mosi_s1;
            cs_n_s1 <= spi_cs_n;
            cs_n_s2 <= cs_n_s1;

            // Default clear single-cycle strobes
            cfg_commit_pulse <= 1'b0;
            fault_w1c_pulse  <= 1'b0;
            la_arm_pulse     <= 1'b0;

            if (cs_n_s2) begin
                bit_cnt  <= 6'd0;
                spi_miso <= 1'b0;
            end else begin
                // Sample MOSI on SCLK rising edge
                if (sclk_rise) begin
                    rx_shift <= {rx_shift[30:0], mosi_s2};

                    if (bit_cnt == 6'd7) begin
                        spi_rw   <= rx_shift[6];
                        spi_addr <= {rx_shift[5:0], mosi_s2};
                    end else if (bit_cnt == 6'd31) begin
                        wdata_full = {rx_shift[22:0], mosi_s2};
                        if (spi_rw) begin
                            // Register Write
                            if (spi_addr < N_PINS[6:0]) begin
                                pin_idx_w = spi_addr[4:0];
                                // Guard against OOB src_sel (> 25); constant-offset decode avoids barrel shifters
                                if (wdata_full[4:0] <= MAX_VALID_SRC) begin
                                    for (w_idx = 0; w_idx < N_PINS; w_idx = w_idx + 1) begin
                                        if (pin_idx_w == w_idx[4:0]) begin
                                            shadow_src_sel[w_idx*5 +: 5]       <= wdata_full[4:0];
                                            shadow_pin_oe[w_idx]               <= wdata_full[5];
                                            shadow_half_duplex[w_idx]          <= wdata_full[6];
                                            shadow_glitch_cycles[w_idx*4 +: 4] <= wdata_full[10:7];
                                        end
                                    end
                                end else begin
                                    cfg_oob_err <= 1'b1;
                                end
                            end else if (spi_addr < 7'h20) begin
                                // Explicit OOB pin index guard (24..31)
                                cfg_oob_err <= 1'b1;
                            end else begin
                                case (spi_addr)
                                    7'h20: begin
                                        if (wdata_full[0]) begin
                                            // Atomic single-cycle shadow -> active commit
                                            active_src_sel       <= shadow_src_sel;
                                            active_pin_oe        <= shadow_pin_oe;
                                            active_half_duplex   <= shadow_half_duplex;
                                            active_glitch_cycles <= shadow_glitch_cycles;
                                            cfg_commit_pulse     <= 1'b1;
                                        end
                                        if (wdata_full[1]) begin
                                            la_arm_pulse <= 1'b1;
                                        end
                                        if (wdata_full[2]) begin
                                            cfg_oob_err <= 1'b0;
                                        end
                                    end
                                    7'h21: begin
                                        cfg_debounce_cycles <= (wdata_full[3:0] == 4'd0) ? 4'd1 : wdata_full[3:0];
                                        cfg_blank_cycles    <= wdata_full[7:4];
                                    end
                                    7'h22: begin
                                        fault_w1c_mask  <= wdata_full[N_PINS-1:0];
                                        fault_w1c_pulse <= 1'b1;
                                    end
                                    7'h24: begin
                                        if (wdata_full[4:0] < N_PINS[4:0]) begin
                                            la_trig_pin  <= wdata_full[4:0];
                                            la_trig_val  <= wdata_full[5];
                                            la_trig_mode <= wdata_full[8:6];
                                            la_prescale  <= wdata_full[16:9];
                                        end else begin
                                            cfg_oob_err <= 1'b1;
                                        end
                                    end
                                    7'h25: la_pre_samples <= wdata_full[LA_AW-1:0];
                                    7'h26: la_trig_pat    <= wdata_full[N_PINS-1:0];
                                    7'h27: la_trig_mask   <= wdata_full[N_PINS-1:0];
                                    7'h28: la_rd_addr     <= wdata_full[LA_AW-1:0];
                                    default: begin
                                        cfg_oob_err <= 1'b1;
                                    end
                                endcase
                            end
                        end else begin
                            // Auto-increment BRAM read address after reading LA_RD_DATA
                            if (spi_addr == 7'h29) begin
                                la_rd_addr <= la_rd_addr + {{(LA_AW-1){1'b0}}, 1'b1};
                            end
                        end
                    end

                    bit_cnt <= bit_cnt + 6'd1;
                end

                // Drive MISO on SCLK falling edge
                if (sclk_fall) begin
                    if (bit_cnt == 6'd8) begin
                        spi_miso <= rdata_mux[23];
                        tx_shift <= {rdata_mux[22:0], 1'b0};
                    end else if ((bit_cnt > 6'd8) && (bit_cnt < 6'd32)) begin
                        spi_miso <= tx_shift[23];
                        tx_shift <= {tx_shift[22:0], 1'b0};
                    end else begin
                        spi_miso <= 1'b0;
                    end
                end
            end
        end
    end

endmodule


// ============================================================================
// Top-Level 56-IO Chip Wrapper with Explicit Lattice iCE40 SB_IO Primitives
// ============================================================================

module fpga_crossbar #(
    parameter integer N_PINS   = 24,
    parameter integer LA_DEPTH = 1024,
    parameter integer LA_AW    = 10
) (
    input  wire              clk,
    input  wire              rst_n,

    // 24x bidirectional FPGA drive pads (FPGA side of 100 Ohm protection resistors)
    inout  wire [N_PINS-1:0] bay_drive,

    // 24x dedicated tile-side contention/data sense inputs (past 100 Ohm resistors)
    input  wire [N_PINS-1:0] tile_sense,

    // 6-pin RP2040 SPI slave + hardware safety interface
    input  wire              spi_sclk,
    input  wire              spi_mosi,
    output wire              spi_miso,
    input  wire              spi_cs_n,
    input  wire              safe_tristate_n,
    output wire              fault_irq
);

    wire [N_PINS-1:0]   core_pin_in;
    wire [N_PINS-1:0]   core_pin_out;
    wire [N_PINS-1:0]   core_pin_oe;

    wire [N_PINS*5-1:0] active_src_sel;
    wire [N_PINS-1:0]   active_pin_oe;
    wire [N_PINS-1:0]   active_half_duplex;
    wire [N_PINS*4-1:0] active_glitch_cycles;
    wire                cfg_commit_pulse;

    wire [3:0]          cfg_debounce_cycles;
    wire [3:0]          cfg_blank_cycles;
    wire                fault_w1c_pulse;
    wire [N_PINS-1:0]   fault_w1c_mask;

    wire [N_PINS-1:0]   contention_fault;
    wire                safe_tristate_active;
    wire [N_PINS-1:0]   sense_live;

    wire                la_arm_pulse;
    wire [4:0]          la_trig_pin;
    wire                la_trig_val;
    wire [2:0]          la_trig_mode;
    wire [7:0]          la_prescale;
    wire [LA_AW-1:0]    la_pre_samples;
    wire [N_PINS-1:0]   la_trig_pat;
    wire [N_PINS-1:0]   la_trig_mask;
    wire [LA_AW-1:0]    la_rd_addr;
    wire [N_PINS-1:0]   la_rd_data;
    wire                la_armed;
    wire                la_capturing;
    wire                la_done;
    wire [LA_AW-1:0]    la_trig_addr;

    fpga_crossbar_spi #(
        .N_PINS(N_PINS),
        .LA_AW(LA_AW)
    ) u_spi (
        .clk(clk),
        .rst_n(rst_n),
        .spi_sclk(spi_sclk),
        .spi_mosi(spi_mosi),
        .spi_miso(spi_miso),
        .spi_cs_n(spi_cs_n),
        .active_src_sel(active_src_sel),
        .active_pin_oe(active_pin_oe),
        .active_half_duplex(active_half_duplex),
        .active_glitch_cycles(active_glitch_cycles),
        .cfg_commit_pulse(cfg_commit_pulse),
        .cfg_debounce_cycles(cfg_debounce_cycles),
        .cfg_blank_cycles(cfg_blank_cycles),
        .fault_w1c_pulse(fault_w1c_pulse),
        .fault_w1c_mask(fault_w1c_mask),
        .contention_fault(contention_fault),
        .fault_irq(fault_irq),
        .safe_tristate_active(safe_tristate_active),
        .sense_live(sense_live),
        .la_arm_pulse(la_arm_pulse),
        .la_trig_pin(la_trig_pin),
        .la_trig_val(la_trig_val),
        .la_trig_mode(la_trig_mode),
        .la_prescale(la_prescale),
        .la_pre_samples(la_pre_samples),
        .la_trig_pat(la_trig_pat),
        .la_trig_mask(la_trig_mask),
        .la_rd_addr(la_rd_addr),
        .la_rd_data(la_rd_data),
        .la_armed(la_armed),
        .la_capturing(la_capturing),
        .la_done(la_done),
        .la_trig_addr(la_trig_addr)
    );

    fpga_crossbar_core #(
        .N_PINS(N_PINS),
        .LA_DEPTH(LA_DEPTH),
        .LA_AW(LA_AW)
    ) u_core (
        .clk(clk),
        .rst_n(rst_n),
        .safe_tristate_n(safe_tristate_n),
        .pin_in(core_pin_in),
        .pin_out(core_pin_out),
        .pin_oe(core_pin_oe),
        .tile_sense(tile_sense),
        .active_src_sel(active_src_sel),
        .active_pin_oe(active_pin_oe),
        .active_half_duplex(active_half_duplex),
        .active_glitch_cycles(active_glitch_cycles),
        .cfg_commit_pulse(cfg_commit_pulse),
        .cfg_debounce_cycles(cfg_debounce_cycles),
        .cfg_blank_cycles(cfg_blank_cycles),
        .fault_w1c_pulse(fault_w1c_pulse),
        .fault_w1c_mask(fault_w1c_mask),
        .contention_fault(contention_fault),
        .fault_irq(fault_irq),
        .safe_tristate_active(safe_tristate_active),
        .sense_live(sense_live),
        .la_arm_pulse(la_arm_pulse),
        .la_trig_pin(la_trig_pin),
        .la_trig_val(la_trig_val),
        .la_trig_mode(la_trig_mode),
        .la_prescale(la_prescale),
        .la_pre_samples(la_pre_samples),
        .la_trig_pat(la_trig_pat),
        .la_trig_mask(la_trig_mask),
        .la_rd_addr(la_rd_addr),
        .la_rd_data(la_rd_data),
        .la_armed(la_armed),
        .la_capturing(la_capturing),
        .la_done(la_done),
        .la_trig_addr(la_trig_addr)
    );

    genvar g;
    generate
        for (g = 0; g < N_PINS; g = g + 1) begin : gen_sb_io
            SB_IO #(
                .PIN_TYPE(6'b1010_01),
                .PULLUP(1'b0)
            ) u_bay_iob (
                .PACKAGE_PIN(bay_drive[g]),
                .OUTPUT_ENABLE(core_pin_oe[g]),
                .D_OUT_0(core_pin_out[g]),
                .D_IN_0(core_pin_in[g])
            );
        end
    endgenerate

endmodule
