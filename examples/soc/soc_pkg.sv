package soc_pkg;
    typedef enum logic [1:0] {ALU_ADD, ALU_SUB, ALU_AND, ALU_OR} alu_op_t;
    typedef struct packed {
        alu_op_t    op;
        logic [2:0] rd, rs1, rs2;
        logic       store;
    } uop_t;
endpackage
