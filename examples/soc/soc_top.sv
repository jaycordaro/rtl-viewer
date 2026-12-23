// Example design: a processor and a UART on a bus, and a chain of synchronisers.
module soc_top #(parameter int STAGES = 4) (
    input  logic clk, rst_n, rxd,
    output logic txd, heartbeat
);
    bus_if bus ();
    logic              irq;
    logic [STAGES:0]   sync;

    assign sync[0] = rxd;
    for (genvar i = 0; i < STAGES; i++) begin : g_sync
        dff u_ff (.clk, .rst_n, .d(sync[i]), .q(sync[i+1]));
    end

    cpu  u_cpu  (.clk, .rst_n, .irq, .bus(bus));
    uart u_uart (.clk, .rst_n, .bus(bus), .rxd(sync[STAGES]), .txd, .irq);

    dff u_beat (.clk, .rst_n, .d(~heartbeat), .q(heartbeat));
endmodule

module dff (input logic clk, rst_n, d, output logic q);
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) q <= 1'b0;
        else        q <= d;
endmodule
