// Three-stage toy processor.
module cpu import soc_pkg::*; (
    input  logic   clk, rst_n, irq,
    bus_if.master  bus
);
    logic [15:0] instr, a, b, y;
    logic        instr_valid, stall;
    uop_t        uop;

    fetch   u_fetch   (.clk, .rst_n, .irq, .stall, .instr, .instr_valid);
    decode  u_decode  (.clk, .rst_n, .instr, .instr_valid, .stall, .uop);
    regfile u_regfile (.clk, .we(~uop.store), .waddr(uop.rd), .wdata(y),
                       .raddr1(uop.rs1), .raddr2(uop.rs2), .rdata1(a), .rdata2(b));
    alu     u_alu     (.op(uop.op), .a, .b, .y);
    lsu     u_lsu     (.clk, .rst_n, .store(uop.store), .addr(y[7:0]), .data(b), .stall, .bus);
endmodule

module fetch (
    input  logic clk, rst_n, irq, stall,
    output logic [15:0] instr,
    output logic        instr_valid
);
    logic [7:0] pc;
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            pc <= '0; instr <= '0; instr_valid <= 1'b0;
        end else if (!stall) begin
            pc <= irq ? 8'h80 : pc + 1'b1;
            instr <= {pc, ~pc};
            instr_valid <= 1'b1;
        end
endmodule

module decode import soc_pkg::*; (
    input  logic clk, rst_n,
    input  logic [15:0] instr,
    input  logic        instr_valid, stall,
    output uop_t        uop
);
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) uop <= '0;
        else if (instr_valid && !stall) uop <= instr[$bits(uop_t)-1:0];
endmodule

module regfile (
    input  logic clk, we,
    input  logic [2:0]  waddr, raddr1, raddr2,
    input  logic [15:0] wdata,
    output logic [15:0] rdata1, rdata2
);
    logic [15:0] mem [8];
    always_ff @(posedge clk) if (we) mem[waddr] <= wdata;
    assign rdata1 = mem[raddr1];
    assign rdata2 = mem[raddr2];
endmodule

module alu import soc_pkg::*; (
    input  alu_op_t op,
    input  logic [15:0] a, b,
    output logic [15:0] y
);
    always_comb
        unique case (op)
            ALU_ADD: y = a + b;
            ALU_SUB: y = a - b;
            ALU_AND: y = a & b;
            ALU_OR:  y = a | b;
        endcase
endmodule

module lsu (
    input  logic clk, rst_n, store,
    input  logic [7:0]  addr,
    input  logic [15:0] data,
    output logic stall,
    bus_if.master bus
);
    assign stall = bus.valid && !bus.ready;
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            bus.valid <= 1'b0; bus.write <= 1'b0; bus.addr <= '0; bus.wdata <= '0;
        end else if (!stall) begin
            bus.valid <= store; bus.write <= store; bus.addr <= addr; bus.wdata <= data;
        end
endmodule
