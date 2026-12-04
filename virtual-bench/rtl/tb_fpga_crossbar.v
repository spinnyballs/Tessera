`timescale 1ns/1ps

module tb_fpga_crossbar;

    localparam integer N_PINS   = 24;
    localparam integer LA_DEPTH = 32;
    localparam integer PIN_W    = $clog2(N_PINS);
    localparam integer LA_AW    = $clog2(LA_DEPTH);

    reg                  clk = 0;
    reg                  rst_n = 0;
    wire [N_PINS-1:0]    bay_pins;

    reg                  cfg_we = 0;
    reg  [PIN_W-1:0]     cfg_pin = 0;
    reg  [PIN_W-1:0]     cfg_src_pin = 0;
    reg                  cfg_oe = 0;
    reg                  cfg_invert_glitch = 0;
    reg                  fault_clr = 0;
    wire [N_PINS-1:0]    contention_fault;

    reg                  la_arm = 0;
    reg  [PIN_W-1:0]     la_trig_pin = 0;
    reg                  la_trig_val = 0;
    reg  [LA_AW-1:0]     la_rd_addr = 0;
    wire [N_PINS-1:0]    la_rd_data;
    wire                 la_armed;
    wire                 la_capturing;
    wire                 la_done;

    // Testbench external tile drivers
    reg  [N_PINS-1:0]    ext_drv_val = {N_PINS{1'b0}};
    reg  [N_PINS-1:0]    ext_drv_oe  = {N_PINS{1'b0}};

    genvar k;
    generate
        for (k = 0; k < N_PINS; k = k + 1) begin : gen_ext
            assign (strong0, strong1) bay_pins[k] = ext_drv_oe[k] ? ext_drv_val[k] : 1'bz;
        end
    endgenerate

    fpga_crossbar #(
        .N_PINS(N_PINS),
        .LA_DEPTH(LA_DEPTH)
    ) dut (
        .clk(clk),
        .rst_n(rst_n),
        .bay_pins(bay_pins),
        .cfg_we(cfg_we),
        .cfg_pin(cfg_pin),
        .cfg_src_pin(cfg_src_pin),
        .cfg_oe(cfg_oe),
        .cfg_invert_glitch(cfg_invert_glitch),
        .fault_clr(fault_clr),
        .contention_fault(contention_fault),
        .la_arm(la_arm),
        .la_trig_pin(la_trig_pin),
        .la_trig_val(la_trig_val),
        .la_rd_addr(la_rd_addr),
        .la_rd_data(la_rd_data),
        .la_armed(la_armed),
        .la_capturing(la_capturing),
        .la_done(la_done)
    );

    always #5 clk = ~clk;

    integer cycle = 0;
    integer trace_fd = 0;
    integer first_trace = 1;
    reg [1023:0] trace_path;

    reg tb_glitch_p5 = 0;

    task automatic log_cycle(input [127:0] phase_tag);
        begin
            if (trace_fd != 0) begin
                if (!first_trace) $fwrite(trace_fd, ",\n");
                first_trace = 0;
                $fwrite(trace_fd,
                    "{\"cycle\":%0d,\"sck_in\":%0d,\"mosi_in\":%0d,\"cs_in\":%0d,\"sck_out\":%0d,\"mosi_out\":%0d,\"cs_out\":%0d,\"fanout_clk2\":%0d,\"fanout_clk3\":%0d,\"glitch_p5\":%0d,\"ext_fight_p5\":%0d,\"fault_p5\":%0d,\"la_capturing\":%0d,\"la_done\":%0d}",
                    cycle,
                    (bay_pins[0] === 1'b1) ? 1 : 0,
                    (bay_pins[1] === 1'b1) ? 1 : 0,
                    (bay_pins[2] === 1'b1) ? 1 : 0,
                    (bay_pins[4] === 1'b1) ? 1 : 0,
                    (bay_pins[5] === 1'b1) ? 1 : 0,
                    (bay_pins[6] === 1'b1) ? 1 : 0,
                    (bay_pins[8] === 1'b1) ? 1 : 0,
                    (bay_pins[12] === 1'b1) ? 1 : 0,
                    tb_glitch_p5 ? 1 : 0,
                    ext_drv_oe[5] ? 1 : 0,
                    (contention_fault[5] === 1'b1) ? 1 : 0,
                    la_capturing ? 1 : 0,
                    la_done ? 1 : 0
                );
            end
        end
    endtask

    task automatic step_clk;
        begin
            @(posedge clk);
            #1;
            cycle = cycle + 1;
            log_cycle("tick");
        end
    endtask

    task automatic prog_pin(
        input integer dst,
        input integer src,
        input integer oe,
        input integer glitch
    );
        begin
            if (dst == 5) tb_glitch_p5 = glitch[0];
            cfg_we            = 1'b1;
            cfg_pin           = dst[PIN_W-1:0];
            cfg_src_pin       = src[PIN_W-1:0];
            cfg_oe            = oe[0];
            cfg_invert_glitch = glitch[0];
            step_clk();
            cfg_we            = 1'b0;
        end
    endtask

    integer idx;
    reg [7:0] tx_byte;
    reg [7:0] rx_byte;
    reg [7:0] la_reconstructed;
    integer err_count = 0;

    initial begin
        if ($value$plusargs("TRACE_OUT=%s", trace_path)) begin
            trace_fd = $fopen(trace_path, "w");
            $fwrite(trace_fd, "{\n\"samples\": [\n");
        end

        // Initial Bay 0 SPI idle state: SCK=0 (P0), MOSI=0 (P1), CS=1 (P2)
        ext_drv_oe[2:0]  = 3'b111;
        ext_drv_val[2:0] = 3'b100; // CS=1, MOSI=0, SCK=0
        rst_n = 0;
        step_clk();
        step_clk();
        rst_n = 1;
        step_clk();

        // TEST 1: Route SPI from Bay 0 (P0=SCK, P1=MOSI, P2=CS) -> Bay 1 (P4, P5, P6)
        // plus 1-to-3 clock fanout (P0 -> P4, P8, P12)
        prog_pin(4,  0, 1, 0); // P4  <- P0 (SCK)
        prog_pin(5,  1, 1, 0); // P5  <- P1 (MOSI)
        prog_pin(6,  2, 1, 0); // P6  <- P2 (CS)
        prog_pin(8,  0, 1, 0); // P8  <- P0 (fanout 2)
        prog_pin(12, 0, 1, 0); // P12 <- P0 (fanout 3)

        // TEST 2: Arm built-in BRAM Logic Analyzer on falling edge (CS == 0) of P6
        la_trig_pin = 6;
        la_trig_val = 1'b0;
        la_arm = 1'b1;
        step_clk();
        la_arm = 1'b0;

        // Assert CS=0 and transmit 8-bit SPI word 0xA5 (1010_0101), capturing on rising SCK
        tx_byte = 8'hA5;
        rx_byte = 8'h00;
        ext_drv_val[2] = 1'b0; // CS = 0
        for (idx = 7; idx >= 0; idx = idx - 1) begin
            ext_drv_val[1] = tx_byte[idx];
            ext_drv_val[0] = 1'b0;
            step_clk();
            // Verify 1-to-3 fanout agrees while SCK=0
            if (bay_pins[4] !== 1'b0 || bay_pins[8] !== 1'b0 || bay_pins[12] !== 1'b0) begin
                $display("FAIL: fanout low mismatch at bit %0d", idx);
                err_count = err_count + 1;
            end
            // Rising edge of SCK
            ext_drv_val[0] = 1'b1;
            step_clk();
            if (bay_pins[4] !== 1'b1 || bay_pins[8] !== 1'b1 || bay_pins[12] !== 1'b1) begin
                $display("FAIL: fanout high mismatch at bit %0d", idx);
                err_count = err_count + 1;
            end
            rx_byte[idx] = bay_pins[5];
        end
        ext_drv_val[0] = 1'b0;
        ext_drv_val[2] = 1'b1; // CS = 1

        if (rx_byte !== 8'hA5) begin
            $display("FAIL Test 1: SPI RX=0x%02h expected 0xA5", rx_byte);
            err_count = err_count + 1;
        end else begin
            $display("PASS Test 1: SPI transfer 0x%02h + 1-to-3 clock fanout verified", rx_byte);
        end

        // Finish remaining LA depth cycles so la_done asserts
        for (idx = 0; idx < LA_DEPTH; idx = idx + 1) begin
            if (!la_done) step_clk();
        end
        if (!la_done) begin
            $display("FAIL Test 2: Logic analyzer did not reach la_done");
            err_count = err_count + 1;
        end else begin
            // Read back BRAM words and reconstruct SPI MOSI sampled on rising SCK (P4 == 1)
            la_reconstructed = 8'h00;
            for (idx = 0; idx < 8; idx = idx + 1) begin
                la_rd_addr = idx * 2 + 1; // cycle of each rising SCK edge after CS trigger
                step_clk();
                la_reconstructed[7 - idx] = la_rd_data[5];
            end
            if (la_reconstructed !== 8'hA5) begin
                $display("FAIL Test 2: BRAM LA reconstructed 0x%02h expected 0xA5", la_reconstructed);
                err_count = err_count + 1;
            end else begin
                $display("PASS Test 2: BRAM Logic Analyzer captured SPI word 0x%02h cleanly", la_reconstructed);
            end
        end

        // TEST 3: Inline fault injection (1-cycle bit-flip glitch on MOSI P5)
        ext_drv_val[1] = 1'b1; // P1 = 1
        step_clk();
        if (bay_pins[5] !== 1'b1) begin
            $display("FAIL Test 3 pre-glitch: expected P5=1");
            err_count = err_count + 1;
        end
        prog_pin(5, 1, 1, 1); // enable invert glitch on P5
        if (bay_pins[5] !== 1'b0) begin
            $display("FAIL Test 3 glitch: expected P5 inverted to 0, got %b", bay_pins[5]);
            err_count = err_count + 1;
        end else begin
            $display("PASS Test 3: Inline fault injector flipped P5 (1 -> 0) for 1 cycle");
        end
        prog_pin(5, 1, 1, 0); // clear glitch
        if (bay_pins[5] !== 1'b1) begin
            $display("FAIL Test 3 post-glitch: expected P5 restored to 1");
            err_count = err_count + 1;
        end

        // TEST 4: External driver contention on P5 -> 3-cycle auto-tristate cutoff
        ext_drv_val[1] = 1'b1; // FPGA drives P5 = 1 (weak)
        step_clk();
        ext_drv_oe[5]  = 1'b1;
        ext_drv_val[5] = 1'b0; // External tile fights with strong 0!
        step_clk(); // mismatch cycle 1
        step_clk(); // mismatch cycle 2
        step_clk(); // mismatch cycle 3 -> fault latches & FPGA goes High-Z!
        if (contention_fault[5] !== 1'b1) begin
            $display("FAIL Test 4: contention_fault[5] did not assert within 3 cycles");
            err_count = err_count + 1;
        end else begin
            // Release external driver; verify FPGA output stays High-Z (z) instead of driving 1
            ext_drv_oe[5] = 1'b0;
            #1;
            if (bay_pins[5] !== 1'bz) begin
                $display("FAIL Test 4: P5 did not auto-tristate to High-Z (got %b)", bay_pins[5]);
                err_count = err_count + 1;
            end else begin
                $display("PASS Test 4: Contention detected in 3 cycles and P5 auto-tristated to High-Z");
            end
        end

        if (trace_fd != 0) begin
            $fwrite(trace_fd, "\n],\n\"errors\": %0d,\n\"spi_rx_hex\": \"0x%02h\",\n\"la_rx_hex\": \"0x%02h\"\n}\n",
                    err_count, rx_byte, la_reconstructed);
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
