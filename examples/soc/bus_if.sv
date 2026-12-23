interface bus_if #(parameter int W = 16);
    logic         valid, ready, write;
    logic [7:0]   addr;
    logic [W-1:0] wdata, rdata;
    modport master (output valid, write, addr, wdata, input ready, rdata);
    modport slave  (input valid, write, addr, wdata, output ready, rdata);
endinterface
