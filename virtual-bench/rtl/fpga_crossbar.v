`timescale 1ns/1ps

// Synthesizable N-pin FPGA Soft Crossbar + Hardware Contention Auto-Cutoff
// + Inline Glitch Injector + Triggered BRAM Logic Analyzer.
module fpga_crossbar #(
    parameter integer N_PINS   = 24,
    parameter integer LA_DEPTH = 64,
    parameter integer PIN_W    = $clog2(N_PINS),
    parameter integer LA_AW    = $clog2(LA_DEPTH)
) (
    input  wire                  clk,
    input  wire                  rst_n,

    // Bidirectional pins wired to bay sockets through 100 Ohm series protection resistors
    inout  wire [N_PINS-1:0]     bay_pins,

    // Synchronous configuration interface (driven by baseboard MCU over SPI)
    input  wire                  cfg_we,
    input  wire [PIN_W-1:0]      cfg_pin,
    input  wire [PIN_W-1:0]      cfg_src_pin,
    input  wire                  cfg_oe,
    input  wire                  cfg_invert_glitch,
    input  wire                  fault_clr,

    // Hardware safety status
    output reg  [N_PINS-1:0]     contention_fault,

    // Built-in BRAM Logic Analyzer interface
    input  wire                  la_arm,
    input  wire [PIN_W-1:0]      la_trig_pin,
    input  wire                  la_trig_val,
    input  wire [LA_AW-1:0]      la_rd_addr,
    output reg  [N_PINS-1:0]     la_rd_data,
    output reg                   la_armed,
    output reg                   la_capturing,
    output reg                   la_done
);

    // Per-pin routing registers
    reg [PIN_W-1:0] src_sel     [0:N_PINS-1];
    reg             pin_oe      [0:N_PINS-1];
    reg             pin_glitch  [0:N_PINS-1];
    reg [1:0]       mismatch_cnt[0:N_PINS-1];

    wire [N_PINS-1:0] driven_val;
    wire [N_PINS-1:0] effective_oe;

    genvar g;
    generate
        for (g = 0; g < N_PINS; g = g + 1) begin : gen_iob
            assign driven_val[g]   = bay_pins[src_sel[g]] ^ pin_glitch[g];
            assign effective_oe[g] = pin_oe[g] & ~contention_fault[g];
            // Model 100 Ohm series protection resistor as weak IOB drive on shared pad wire
            // so strong external drivers win resolution and trigger contention detection.
            bufif1 (weak0, weak1) iob_drv (bay_pins[g], driven_val[g], effective_oe[g]);
        end
    endgenerate

    // Logic analyzer BRAM
    reg [N_PINS-1:0] la_mem [0:LA_DEPTH-1];
    reg [LA_AW-1:0]  la_wr_ptr;

    integer i;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            contention_fault <= {N_PINS{1'b0}};
            la_armed         <= 1'b0;
            la_capturing     <= 1'b0;
            la_done          <= 1'b0;
            la_wr_ptr        <= {LA_AW{1'b0}};
            la_rd_data       <= {N_PINS{1'b0}};
            for (i = 0; i < N_PINS; i = i + 1) begin
                src_sel[i]      <= {PIN_W{1'b0}};
                pin_oe[i]       <= 1'b0;
                pin_glitch[i]   <= 1'b0;
                mismatch_cnt[i] <= 2'd0;
            end
        end else begin
            // 1. Register programming
            if (cfg_we) begin
                src_sel[cfg_pin]    <= cfg_src_pin;
                pin_oe[cfg_pin]     <= cfg_oe;
                pin_glitch[cfg_pin] <= cfg_invert_glitch;
            end

            // 2. Hardware contention detector & immediate High-Z cutoff (>= 3 consecutive cycles)
            if (fault_clr) begin
                contention_fault <= {N_PINS{1'b0}};
                for (i = 0; i < N_PINS; i = i + 1) begin
                    mismatch_cnt[i] <= 2'd0;
                end
            end else begin
                for (i = 0; i < N_PINS; i = i + 1) begin
                    if (effective_oe[i] && (bay_pins[i] !== driven_val[i])) begin
                        if (mismatch_cnt[i] >= 2'd2) begin
                            contention_fault[i] <= 1'b1;
                            mismatch_cnt[i]     <= 2'd0;
                        end else begin
                            mismatch_cnt[i] <= mismatch_cnt[i] + 2'd1;
                        end
                    end else begin
                        mismatch_cnt[i] <= 2'd0;
                    end
                end
            end

            // 3. Triggered BRAM Logic Analyzer
            if (la_arm) begin
                la_armed     <= 1'b1;
                la_capturing <= 1'b0;
                la_done      <= 1'b0;
                la_wr_ptr    <= {LA_AW{1'b0}};
            end else if (la_armed && !la_capturing) begin
                if (bay_pins[la_trig_pin] === la_trig_val) begin
                    la_armed            <= 1'b0;
                    la_capturing        <= 1'b1;
                    la_mem[0]           <= bay_pins;
                    la_wr_ptr           <= {{(LA_AW-1){1'b0}}, 1'b1};
                end
            end else if (la_capturing) begin
                la_mem[la_wr_ptr] <= bay_pins;
                if (la_wr_ptr == LA_DEPTH - 1) begin
                    la_capturing <= 1'b0;
                    la_done      <= 1'b1;
                end else begin
                    la_wr_ptr <= la_wr_ptr + {{(LA_AW-1){1'b0}}, 1'b1};
                end
            end

            // BRAM synchronous read port
            la_rd_data <= la_mem[la_rd_addr];
        end
    end

endmodule
