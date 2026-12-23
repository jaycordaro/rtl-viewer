module uart (
    input  logic clk, rst_n,
    bus_if.slave bus,
    input  logic rxd,
    output logic txd, irq
);
    logic       tick, tx_start, tx_busy, rx_valid;
    logic [7:0] tx_data, rx_data;

    baud_gen u_baud (.clk, .rst_n, .tick);
    uart_tx  u_tx   (.clk, .rst_n, .tick, .start(tx_start), .data(tx_data), .busy(tx_busy), .txd);
    uart_rx  u_rx   (.clk, .rst_n, .tick, .rxd, .data(rx_data), .valid(rx_valid));

    assign tx_start  = bus.valid && bus.write && !tx_busy;
    assign tx_data   = bus.wdata[7:0];
    assign bus.ready = !tx_busy;
    assign bus.rdata = {8'h00, rx_data};
    assign irq       = rx_valid;
endmodule

module baud_gen #(parameter int DIV = 16) (input logic clk, rst_n, output logic tick);
    logic [7:0] cnt;
    assign tick = cnt == 8'(DIV - 1);
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) cnt <= '0;
        else cnt <= tick ? '0 : cnt + 1'b1;
endmodule

module uart_tx (
    input  logic clk, rst_n, tick, start,
    input  logic [7:0] data,
    output logic busy, txd
);
    logic [9:0] sh;
    assign busy = sh != '0;
    assign txd  = busy ? sh[0] : 1'b1;
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) sh <= '0;
        else if (start && !busy) sh <= {1'b1, data, 1'b0};
        else if (tick) sh <= sh >> 1;
endmodule

module uart_rx (
    input  logic clk, rst_n, tick, rxd,
    output logic [7:0] data,
    output logic valid
);
    logic [2:0] n;
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            data <= '0; n <= '0; valid <= 1'b0;
        end else begin
            valid <= tick && n == 3'd7;
            if (tick) begin data <= {rxd, data[7:1]}; n <= n + 1'b1; end
        end
endmodule
