`timescale 1ns/1ps

// Behavioral simulation model of Lattice iCE40 SB_IO (simple tristate output + input)
// Used only by iverilog simulation; Yosys synthesis loads its built-in +/ice40/cells_sim.v.
module SB_IO #(
    parameter [5:0] PIN_TYPE = 6'b0000_00,
    parameter [0:0] PULLUP   = 1'b0
) (
    inout  wire PACKAGE_PIN,
    input  wire OUTPUT_ENABLE,
    input  wire D_OUT_0,
    output wire D_IN_0
);
    assign PACKAGE_PIN = OUTPUT_ENABLE ? D_OUT_0 : 1'bz;
    assign D_IN_0      = PACKAGE_PIN;
endmodule


module tb_fpga_crossbar;

    localparam integer N_PINS   = 24;
    localparam integer LA_DEPTH = 1024;
    localparam integer LA_AW    = 10;

    // Register addresses (matches fpga_crossbar_spi)
    localparam [6:0] REG_CTRL_COMMIT = 7'h20;
    localparam [6:0] REG_SAFETY_CFG  = 7'h21;
    localparam [6:0] REG_FAULT_W1C   = 7'h22;
    localparam [6:0] REG_STATUS      = 7'h23;
    localparam [6:0] REG_LA_TRIG_CFG = 7'h24;
    localparam [6:0] REG_LA_PRE_TRIG = 7'h25;
    localparam [6:0] REG_LA_TRIG_PAT = 7'h26;
    localparam [6:0] REG_LA_TRIG_MSK = 7'h27;
    localparam [6:0] REG_LA_RD_ADDR  = 7'h28;
    localparam [6:0] REG_LA_RD_DATA  = 7'h29;
    localparam [6:0] REG_PIN_SENSE   = 7'h2A;

    localparam [4:0] SRC_CONST_0 = 5'd24;
    localparam [4:0] SRC_CONST_1 = 5'd25;

    reg               clk = 1'b0;
    reg               rst_n = 1'b0;
    wire [N_PINS-1:0] bay_drive;
    wire [N_PINS-1:0] tile_sense;

    reg               spi_sclk = 1'b0;
    reg               spi_mosi = 1'b0;
    wire              spi_miso;
    reg               spi_cs_n = 1'b1;
    reg               safe_tristate_n = 1'b1;
    wire              fault_irq;

    // Physical 100 Ohm series-protection fixture:
    // FPGA pad (bay_drive) connects across 100 Ohm to the tile socket (tile_sense).
    // When an external tile drives (~25 Ohm) against the FPGA (~30 Ohm + 100 Ohm),
    // the tile side resolves to the external tile's logic level (0.53V / 2.77V)
    // while bay_drive stays near the FPGA's own rail (2.66V / 0.64V).
    reg [N_PINS-1:0] ext_drv_val = {N_PINS{1'b0}};
    reg [N_PINS-1:0] ext_drv_oe  = {N_PINS{1'b0}};
    reg [N_PINS-1:0] ext_pullup  = {N_PINS{1'b0}};

    genvar k;
    generate
        for (k = 0; k < N_PINS; k = k + 1) begin : gen_resistor_fixture
            assign tile_sense[k] = ext_drv_oe[k] ? ext_drv_val[k] :
                                   ((bay_drive[k] !== 1'bz) ? bay_drive[k] :
                                    (ext_pullup[k] ? 1'b1 : 1'b0));
        end
    endgenerate

    fpga_crossbar #(
        .N_PINS(N_PINS),
        .LA_DEPTH(LA_DEPTH),
        .LA_AW(LA_AW)
    ) dut (
        .clk(clk),
        .rst_n(rst_n),
        .bay_drive(bay_drive),
        .tile_sense(tile_sense),
        .spi_sclk(spi_sclk),
        .spi_mosi(spi_mosi),
        .spi_miso(spi_miso),
        .spi_cs_n(spi_cs_n),
        .safe_tristate_n(safe_tristate_n),
        .fault_irq(fault_irq)
    );

    // 10 ns simulation tick (RTL is cycle-based; the Rev-1 board clock is 48 MHz per the P0.7 nextpnr/icetime gate)
    always #5 clk = ~clk;

    integer cycle = 0;
    integer trace_fd = 0;
    integer first_trace = 1;
    reg [1023:0] trace_path;
    reg tb_glitch_p5 = 1'b0;
    reg tb_log_enable = 1'b0;

    task automatic log_cycle;
        begin
            if (trace_fd != 0 && tb_log_enable) begin
                if (!first_trace) $fwrite(trace_fd, ",\n");
                first_trace = 0;
                $fwrite(trace_fd,
                    "{\"cycle\":%0d,\"sck_in\":%0d,\"mosi_in\":%0d,\"cs_in\":%0d,\"sck_out\":%0d,\"mosi_out\":%0d,\"cs_out\":%0d,\"fanout_clk2\":%0d,\"fanout_clk3\":%0d,\"glitch_p5\":%0d,\"ext_fight_p5\":%0d,\"fault_p5\":%0d,\"la_capturing\":%0d,\"la_done\":%0d}",
                    cycle,
                    (tile_sense[0] === 1'b1) ? 1 : 0,
                    (tile_sense[1] === 1'b1) ? 1 : 0,
                    (tile_sense[2] === 1'b1) ? 1 : 0,
                    (tile_sense[4] === 1'b1) ? 1 : 0,
                    (tile_sense[5] === 1'b1) ? 1 : 0,
                    (tile_sense[6] === 1'b1) ? 1 : 0,
                    (tile_sense[8] === 1'b1) ? 1 : 0,
                    (tile_sense[12] === 1'b1) ? 1 : 0,
                    tb_glitch_p5 ? 1 : 0,
                    ext_drv_oe[5] ? 1 : 0,
                    (dut.contention_fault[5] === 1'b1) ? 1 : 0,
                    dut.la_capturing ? 1 : 0,
                    dut.la_done ? 1 : 0
                );
            end
        end
    endtask

    task automatic step_clk(input integer n);
        integer s;
        begin
            for (s = 0; s < n; s = s + 1) begin
                @(posedge clk);
                #1;
                cycle = cycle + 1;
                log_cycle();
            end
        end
    endtask

    // 12.5 MHz RP2040 SPI Mode 0 Master BFM (80 ns period = 8 system clocks, realistic post-P&R ceiling)
    task automatic spi_xfer(
        input  [0:0]  rw,
        input  [6:0]  addr,
        input  [23:0] wdata,
        output [23:0] rdata
    );
        reg [31:0] frame;
        integer b;
        begin
            frame = {rw, addr, wdata};
            rdata = 24'd0;
            spi_sclk = 1'b0;
            spi_mosi = frame[31];
            spi_cs_n = 1'b0;
            step_clk(4); // CS setup (40 ns)

            for (b = 31; b >= 0; b = b - 1) begin
                spi_mosi = frame[b];
                step_clk(4); // 40 ns low half-period
                spi_sclk = 1'b1;
                if (b < 24) begin
                    rdata[b] = spi_miso;
                end
                step_clk(4); // 40 ns high half-period
                spi_sclk = 1'b0;
            end

            step_clk(4); // CS hold (40 ns)
            spi_cs_n = 1'b1;
            spi_mosi = 1'b0;
            step_clk(4); // inter-frame gap (40 ns)
        end
    endtask

    task automatic spi_write(input [6:0] addr, input [23:0] wdata);
        reg [23:0] dummy;
        begin
            spi_xfer(1'b1, addr, wdata, dummy);
        end
    endtask

    task automatic spi_read(input [6:0] addr, output [23:0] rdata);
        begin
            spi_xfer(1'b0, addr, 24'd0, rdata);
        end
    endtask

    task automatic prog_shadow_pin(
        input integer dst,
        input integer src,
        input integer oe,
        input integer hd,
        input integer glitch_cyc
    );
        reg [23:0] payload;
        begin
            payload = {13'd0, glitch_cyc[3:0], hd[0], oe[0], src[4:0]};
            spi_write(dst[6:0], payload);
        end
    endtask

    integer idx;
    integer err_count = 0;
    reg [7:0]  tx_byte;
    reg [7:0]  rx_byte;
    reg [7:0]  la_reconstructed;
    reg [23:0] rd_val;
    reg [23:0] rd_word0;
    reg [23:0] rd_word1023;
    reg [23:0] rd_pre;
    reg [9:0]  trig_addr;
    reg [9:0]  check_addr;
    integer    wait_cyc;
    integer    glitch_low_cycles;
    reg        monitor_glitch_p5 = 1'b0;

    always @(posedge clk) begin
        if (monitor_glitch_p5 && (bay_drive[5] === 1'b0)) begin
            glitch_low_cycles = glitch_low_cycles + 1;
        end
    end

    initial begin
        if ($value$plusargs("TRACE_OUT=%s", trace_path)) begin
            trace_fd = $fopen(trace_path, "w");
            $fwrite(trace_fd, "{\n\"samples\": [\n");
        end

        // Idle Bay 0 SPI master outputs: SCK=0 (P0), MOSI=0 (P1), CS=1 (P2)
        ext_drv_oe[2:0]  = 3'b111;
        ext_drv_val[2:0] = 3'b100;
        safe_tristate_n  = 1'b1;
        rst_n            = 1'b0;
        step_clk(4);
        rst_n            = 1'b1;
        step_clk(4);

        // ====================================================================
        // TEST 1: SPI Config + Atomic Double-Buffered cfg_commit + 1:3 Fanout
        // ====================================================================
        prog_shadow_pin(4,  0, 1, 0, 0); // P4  <- P0 (SCK)
        prog_shadow_pin(5,  1, 1, 0, 0); // P5  <- P1 (MOSI)
        prog_shadow_pin(6,  2, 1, 0, 0); // P6  <- P2 (CS)
        prog_shadow_pin(8,  0, 1, 0, 0); // P8  <- P0 (fanout 2)
        prog_shadow_pin(12, 0, 1, 0, 0); // P12 <- P0 (fanout 3)

        // Verify shadow writes did NOT glitch live pins before cfg_commit!
        if (bay_drive[4] !== 1'bz || bay_drive[5] !== 1'bz || bay_drive[6] !== 1'bz) begin
            $display("FAIL Test 1: shadow writes prematurely activated outputs before cfg_commit");
            err_count = err_count + 1;
        end

        // Atomic commit all 5 pins simultaneously
        spi_write(REG_CTRL_COMMIT, 24'h000001);
        step_clk(4);

        if (bay_drive[6] !== 1'b1 || bay_drive[4] !== 1'b0 || bay_drive[8] !== 1'b0 || bay_drive[12] !== 1'b0) begin
            $display("FAIL Test 1: atomic cfg_commit did not drive P4/P6/P8/P12 cleanly");
            err_count = err_count + 1;
        end

        // ====================================================================
        // TEST 2: 1024-Depth Circular Pre-Trigger BRAM LA + Prescaler + SPI Transfer
        // ====================================================================
        // Configure LA: falling edge on P6 (mode=2), prescale=1 (every 2 clocks), pre_samples=16
        spi_write(REG_LA_PRE_TRIG, 24'd16);
        spi_write(REG_LA_TRIG_CFG, {7'd0, 8'd1, 3'd2, 1'b0, 5'd6});
        spi_write(REG_CTRL_COMMIT, 24'h000002); // arm LA

        // Drive recognizable pre-trigger pattern on P1=1 for 40 clocks (>16 prescaled samples)
        ext_drv_val[1] = 1'b1;
        step_clk(44);
        ext_drv_val[1] = 1'b0;
        step_clk(8);

        // Enable compact JSON waveform logging for the active SPI + glitch + contention sequence
        tb_log_enable = 1'b1;

        // Assert CS=0 (triggers LA on falling edge of P6) and transmit 0xA5 at 12.5 MHz SPI
        tx_byte = 8'hA5;
        rx_byte = 8'h00;
        ext_drv_val[2] = 1'b0; // CS = 0
        step_clk(4);
        for (idx = 7; idx >= 0; idx = idx - 1) begin
            ext_drv_val[1] = tx_byte[idx];
            ext_drv_val[0] = 1'b0;
            step_clk(6);
            if (tile_sense[4] !== 1'b0 || tile_sense[8] !== 1'b0 || tile_sense[12] !== 1'b0) begin
                $display("FAIL Test 1: fanout low mismatch at bit %0d", idx);
                err_count = err_count + 1;
            end
            ext_drv_val[0] = 1'b1;
            step_clk(6);
            if (tile_sense[4] !== 1'b1 || tile_sense[8] !== 1'b1 || tile_sense[12] !== 1'b1) begin
                $display("FAIL Test 1: fanout high mismatch at bit %0d", idx);
                err_count = err_count + 1;
            end
            rx_byte[idx] = tile_sense[5];
        end
        ext_drv_val[0] = 1'b0;
        ext_drv_val[2] = 1'b1; // CS = 1
        step_clk(6);
        tb_log_enable = 1'b0;

        if (rx_byte !== 8'hA5) begin
            $display("FAIL Test 1: SPI RX=0x%02h expected 0xA5", rx_byte);
            err_count = err_count + 1;
        end else begin
            $display("PASS Test 1: Atomic SPI commit + 0x%02h transfer + 1:3 clock fanout verified", rx_byte);
        end

        // Wait for 1024-sample prescaled BRAM capture to complete
        wait_cyc = 0;
        while (!dut.la_done && wait_cyc < 3000) begin
            step_clk(10);
            wait_cyc = wait_cyc + 10;
        end

        spi_read(REG_STATUS, rd_val);
        if (rd_val[2] !== 1'b1) begin
            $display("FAIL Test 2: BRAM LA did not complete (STATUS=0x%06h)", rd_val);
            err_count = err_count + 1;
        end else begin
            trig_addr = rd_val[15:6];
            // Verify pre-trigger sample 10 ticks before trigger had P1=1 (and P6=1 before CS fell!)
            check_addr = trig_addr - 10'd10;
            spi_write(REG_LA_RD_ADDR, {14'd0, check_addr});
            spi_read(REG_LA_RD_DATA, rd_pre);
            if (rd_pre[6] !== 1'b1 || rd_pre[1] !== 1'b1) begin
                $display("FAIL Test 2: pre-trigger BRAM word @%0d expected P6=1,P1=1 got 0x%06h", check_addr, rd_pre);
                err_count = err_count + 1;
            end

            // Reconstruct transmitted 0xA5 from BRAM samples using rising SCK (P4) after trig_addr
            la_reconstructed = 8'h00;
            begin : la_decode_blk
                integer k_rd;
                integer bit_pos;
                reg prev_sck;
                reg [23:0] sample_w;
                bit_pos = 7;
                prev_sck = 1'b0;
                spi_write(REG_LA_RD_ADDR, {14'd0, trig_addr});
                for (k_rd = 0; k_rd < 90 && bit_pos >= 0; k_rd = k_rd + 1) begin
                    spi_read(REG_LA_RD_DATA, sample_w); // auto-increments LA_RD_ADDR
                    if (!prev_sck && sample_w[4]) begin
                        la_reconstructed[bit_pos] = sample_w[5];
                        bit_pos = bit_pos - 1;
                    end
                    prev_sck = sample_w[4];
                end
            end

            // Explicitly verify BRAM boundary words 0 and 1023 read back cleanly over SPI
            spi_write(REG_LA_RD_ADDR, 24'd0);
            spi_read(REG_LA_RD_DATA, rd_word0);
            spi_write(REG_LA_RD_ADDR, 24'd1023);
            spi_read(REG_LA_RD_DATA, rd_word1023);

            if (la_reconstructed !== 8'hA5 || (^rd_word0 === 1'bx) || (^rd_word1023 === 1'bx)) begin
                $display("FAIL Test 2: 1024-BRAM LA reconstructed 0x%02h (expected 0xA5), w0=0x%06h w1023=0x%06h",
                         la_reconstructed, rd_word0, rd_word1023);
                err_count = err_count + 1;
            end else begin
                $display("PASS Test 2: 1024-depth circular pre-trigger BRAM LA (trig_addr=%0d, rx=0x%02h, boundary 0/1023 OK)",
                         trig_addr, la_reconstructed);
            end
        end

        // ====================================================================
        // TEST 3: Masked Pattern Trigger Mode (mode=3)
        // ====================================================================
        ext_drv_oe[11:9]  = 3'b111;
        ext_drv_val[11:9] = 3'b000;
        spi_write(REG_LA_PRE_TRIG, 24'd4);
        spi_write(REG_LA_TRIG_PAT, 24'h000A00); // P11=1, P10=0, P9=1 -> bits 11,10,9 = 101
        spi_write(REG_LA_TRIG_MSK, 24'h000E00); // mask bits 11..9
        spi_write(REG_LA_TRIG_CFG, {7'd0, 8'd0, 3'd3, 1'b0, 5'd0}); // mode=3 pattern, prescale=0
        spi_write(REG_CTRL_COMMIT, 24'h000002);
        step_clk(12);
        ext_drv_val[11:9] = 3'b011; // non-matching
        step_clk(8);
        if (dut.la_capturing || dut.la_done) begin
            $display("FAIL Test 3: pattern trigger false-fired on non-matching pattern");
            err_count = err_count + 1;
        end
        ext_drv_val[11:9] = 3'b101; // exact match!
        wait_cyc = 0;
        while (!dut.la_done && wait_cyc < 1200) begin
            step_clk(10);
            wait_cyc = wait_cyc + 10;
        end
        if (!dut.la_done) begin
            $display("FAIL Test 3: masked pattern trigger did not fire");
            err_count = err_count + 1;
        end else begin
            $display("PASS Test 3: 24-bit masked pattern trigger verified");
        end
        ext_drv_oe[11:9] = 3'b000;

        // ====================================================================
        // TEST 4: Constant 0/1 Tie-Offs + Pulse-Counted Auto-Clearing Glitch
        // ====================================================================
        prog_shadow_pin(14, SRC_CONST_1, 1, 0, 0); // P14 <- const 1
        prog_shadow_pin(15, SRC_CONST_0, 1, 0, 0); // P15 <- const 0
        ext_drv_val[1] = 1'b1; // P1=1 -> P5=1 normally
        // Program exact 3-cycle pulse glitch on P5 and verify exact cycle count
        prog_shadow_pin(5, 1, 1, 0, 3);
        glitch_low_cycles = 0;
        monitor_glitch_p5 = 1'b1;
        tb_log_enable = 1'b1;
        tb_glitch_p5 = 1'b1;
        spi_write(REG_CTRL_COMMIT, 24'h000001);
        step_clk(6);
        monitor_glitch_p5 = 1'b0;
        tb_glitch_p5 = 1'b0;
        tb_log_enable = 1'b0;
        if (bay_drive[14] !== 1'b1 || bay_drive[15] !== 1'b0) begin
            $display("FAIL Test 4: constant tie-offs P14=%b P15=%b", bay_drive[14], bay_drive[15]);
            err_count = err_count + 1;
        end else if (glitch_low_cycles !== 3 || bay_drive[5] !== 1'b1) begin
            $display("FAIL Test 4: expected exact 3-cycle glitch pulse & auto-restore (low_cyc=%0d, P5=%b)",
                     glitch_low_cycles, bay_drive[5]);
            err_count = err_count + 1;
        end else begin
            // Also verify continuous glitch mode (15) holds inverted until cleared
            prog_shadow_pin(5, 1, 1, 0, 15);
            spi_write(REG_CTRL_COMMIT, 24'h000001);
            step_clk(4);
            if (bay_drive[5] !== 1'b0) begin
                $display("FAIL Test 4: continuous glitch (15) did not invert P5");
                err_count = err_count + 1;
            end
            prog_shadow_pin(5, 1, 1, 0, 0);
            spi_write(REG_CTRL_COMMIT, 24'h000001);
            step_clk(4);
            if (bay_drive[5] !== 1'b1) begin
                $display("FAIL Test 4: clearing glitch did not restore P5=1");
                err_count = err_count + 1;
            end else begin
                $display("PASS Test 4: Constant 0/1 tie-offs + pulse-counted & continuous glitch injector verified");
            end
        end

        // ====================================================================
        // TEST 5: OOB Index Guards & Hardware Self-Loop Prevention
        // ====================================================================
        spi_write(7'd27, 24'h000021);           // OOB pin index 27 (>= 24)
        spi_write(7'd16, 24'h00003D);           // OOB src_sel 29 (> 25)
        spi_read(REG_STATUS, rd_val);
        if (rd_val[5] !== 1'b1) begin
            $display("FAIL Test 5: cfg_oob_err bit did not assert on OOB writes (STATUS=0x%06h)", rd_val);
            err_count = err_count + 1;
        end
        spi_write(REG_CTRL_COMMIT, 24'h000004); // clear cfg_oob_err
        spi_read(REG_STATUS, rd_val);
        if (rd_val[5] !== 1'b0) begin
            $display("FAIL Test 5: cfg_oob_err did not clear");
            err_count = err_count + 1;
        end

        // Self-loop guard: program P16 <- P16, oe=1 -> hardware MUST force bay_drive[16] High-Z
        prog_shadow_pin(16, 16, 1, 0, 0);
        spi_write(REG_CTRL_COMMIT, 24'h000001);
        step_clk(4);
        if (bay_drive[16] !== 1'bz) begin
            $display("FAIL Test 5: self-loop pin P16 was not blocked (bay_drive[16]=%b)", bay_drive[16]);
            err_count = err_count + 1;
        end else begin
            $display("PASS Test 5: OOB index guards and hardware self-loop prevention verified");
        end

        // ====================================================================
        // TEST 6: 2-Cycle Glitch Immunity + Tile-Side Contention Cutoff + Fault LA + Per-Pin W1C
        // ====================================================================
        // Set debounce=3, blank=3; arm LA in hardware fault trigger mode (mode=4, pre_samples=8)
        spi_write(REG_SAFETY_CFG, {16'd0, 4'd3, 4'd3});
        spi_write(REG_LA_PRE_TRIG, 24'd8);
        spi_write(REG_LA_TRIG_CFG, {7'd0, 8'd0, 3'd4, 1'b0, 5'd0}); // mode=4 fault trigger
        spi_write(REG_CTRL_COMMIT, 24'h000002);
        step_clk(16);

        // 6a. 2-cycle transient external fight on P5 must NOT false-trip (debounce=3)
        ext_drv_val[1] = 1'b1; // P5 drives 1
        ext_drv_val[2] = 1'b1; // P6 drives 1
        step_clk(6);
        ext_drv_oe[5]  = 1'b1;
        ext_drv_val[5] = 1'b0;
        step_clk(2);
        ext_drv_oe[5]  = 1'b0;
        step_clk(6);
        if (fault_irq !== 1'b0 || bay_drive[5] !== 1'b1) begin
            $display("FAIL Test 6a: 2-cycle glitch false-tripped contention cutoff (irq=%b, P5=%b)", fault_irq, bay_drive[5]);
            err_count = err_count + 1;
        end

        // 6b. Sustained external fight on BOTH P5 and P6 -> tile_sense drops to 0 while bay_drive=1 -> trips!
        tb_log_enable = 1'b1;
        ext_drv_oe[5]  = 1'b1; ext_drv_val[5] = 1'b0;
        ext_drv_oe[6]  = 1'b1; ext_drv_val[6] = 1'b0;
        step_clk(8); // 2-FF sync + 3 debounce cycles -> cutoff!
        tb_log_enable = 1'b0;

        spi_read(REG_FAULT_W1C, rd_val);
        if (fault_irq !== 1'b1 || rd_val[5] !== 1'b1 || rd_val[6] !== 1'b1) begin
            $display("FAIL Test 6b: tile-side contention did not latch P5 & P6 (irq=%b, faults=0x%06h)", fault_irq, rd_val);
            err_count = err_count + 1;
        end
        if (bay_drive[5] !== 1'bz || bay_drive[6] !== 1'bz) begin
            $display("FAIL Test 6b: faulted pins did not auto-tristate (P5=%b, P6=%b)", bay_drive[5], bay_drive[6]);
            err_count = err_count + 1;
        end

        // Wait for fault-triggered LA capture to finish
        wait_cyc = 0;
        while (!dut.la_done && wait_cyc < 1200) begin
            step_clk(10);
            wait_cyc = wait_cyc + 10;
        end
        if (!dut.la_done) begin
            $display("FAIL Test 6b: fault-triggered BRAM LA did not complete");
            err_count = err_count + 1;
        end

        // 6c. Per-pin W1C: release P5 ONLY, keep P6 shorted, write W1C bit 5 -> P5 recovers, P6 stays High-Z!
        ext_drv_oe[5] = 1'b0;
        step_clk(4);
        spi_write(REG_FAULT_W1C, 24'h000020); // W1C bit 5 only
        step_clk(4);
        spi_read(REG_FAULT_W1C, rd_val);
        if (rd_val[5] !== 1'b0 || rd_val[6] !== 1'b1 || bay_drive[5] !== 1'b1 || bay_drive[6] !== 1'bz) begin
            $display("FAIL Test 6c: per-pin W1C failed (faults=0x%06h, P5=%b, P6=%b)", rd_val, bay_drive[5], bay_drive[6]);
            err_count = err_count + 1;
        end else begin
            $display("PASS Test 6: 2-cycle immunity + tile-side contention cutoff + fault LA + per-pin W1C verified");
        end
        // Clean up P6
        ext_drv_oe[6] = 1'b0;
        step_clk(4);
        spi_write(REG_FAULT_W1C, 24'h000040);
        step_clk(4);

        // ====================================================================
        // TEST 7: Hardware safe_tristate_n Safety Kill Interlock
        // ====================================================================
        safe_tristate_n = 1'b0;
        #1; // Immediate hardware gate even before next clock!
        if (bay_drive[4] !== 1'bz || bay_drive[5] !== 1'bz || bay_drive[14] !== 1'bz) begin
            $display("FAIL Test 7: safe_tristate_n did not immediately tristate outputs");
            err_count = err_count + 1;
        end
        step_clk(4);
        spi_read(REG_STATUS, rd_val);
        if (rd_val[3] !== 1'b1) begin
            $display("FAIL Test 7: safe_tristate_active status bit not set");
            err_count = err_count + 1;
        end
        safe_tristate_n = 1'b1;
        step_clk(6);
        if (bay_drive[14] !== 1'b1) begin
            $display("FAIL Test 7: outputs did not resume after releasing safe_tristate_n");
            err_count = err_count + 1;
        end else begin
            $display("PASS Test 7: Hardware safe_tristate_n interlock verified");
        end

        // ====================================================================
        // TEST 8: Half-Duplex (SWDIO / 1-Wire) Bidirectional Turnaround
        // ====================================================================
        ext_pullup[18] = 1'b1;
        ext_pullup[19] = 1'b1;
        prog_shadow_pin(18, 19, 1, 1, 0); // P18 <-> P19 half-duplex
        prog_shadow_pin(19, 18, 1, 1, 0);
        spi_write(REG_CTRL_COMMIT, 24'h000001);
        step_clk(6);

        if (bay_drive[18] !== 1'bz || bay_drive[19] !== 1'bz || tile_sense[18] !== 1'b1 || tile_sense[19] !== 1'b1) begin
            $display("FAIL Test 8: half-duplex idle expected High-Z/pulled-up");
            err_count = err_count + 1;
        end

        // Forward: external tile pulls P18 low -> FPGA drives P19=0 while keeping P18 High-Z
        ext_drv_oe[18] = 1'b1; ext_drv_val[18] = 1'b0;
        step_clk(6);
        if (bay_drive[19] !== 1'b0 || bay_drive[18] !== 1'bz) begin
            $display("FAIL Test 8 forward: P19=%b (exp 0), P18=%b (exp z)", bay_drive[19], bay_drive[18]);
            err_count = err_count + 1;
        end
        // Release P18 -> must cleanly return to idle with zero latch-up!
        ext_drv_oe[18] = 1'b0;
        step_clk(10);
        if (bay_drive[18] !== 1'bz || bay_drive[19] !== 1'bz || tile_sense[18] !== 1'b1 || tile_sense[19] !== 1'b1) begin
            $display("FAIL Test 8 turnaround release: latch-up detected (P18=%b, P19=%b)", bay_drive[18], bay_drive[19]);
            err_count = err_count + 1;
        end

        // Reverse: external tile pulls P19 low -> FPGA drives P18=0 while keeping P19 High-Z
        ext_drv_oe[19] = 1'b1; ext_drv_val[19] = 1'b0;
        step_clk(6);
        if (bay_drive[18] !== 1'b0 || bay_drive[19] !== 1'bz) begin
            $display("FAIL Test 8 reverse: P18=%b (exp 0), P19=%b (exp z)", bay_drive[18], bay_drive[19]);
            err_count = err_count + 1;
        end
        ext_drv_oe[19] = 1'b0;
        step_clk(10);
        if (bay_drive[18] !== 1'bz || bay_drive[19] !== 1'bz) begin
            $display("FAIL Test 8 reverse release: latch-up detected");
            err_count = err_count + 1;
        end else begin
            $display("PASS Test 8: Half-duplex (SWDIO/1-Wire) bidirectional turnaround verified (zero latch-up)");
        end

        if (trace_fd != 0) begin
            $fwrite(trace_fd, "\n],\n\"errors\": %0d,\n\"spi_rx_hex\": \"0x%02h\",\n\"la_rx_hex\": \"0x%02h\",\n\"la_depth\": %0d,\n\"total_ios\": 56\n}\n",
                    err_count, rx_byte, la_reconstructed, LA_DEPTH);
            $fclose(trace_fd);
        end

        if (err_count == 0) begin
            $display("ALL FPGA CROSSBAR TESTS PASSED");
            $finish;
        end else begin
            $display("FPGA CROSSBAR TESTS FAILED WITH %0d ERRORS", err_count);
            $fatal(1);
        end
    end

endmodule
