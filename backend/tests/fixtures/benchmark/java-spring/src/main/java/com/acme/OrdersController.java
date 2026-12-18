package com.acme;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
public class OrdersController {
    // Framework route definitions: not outbound API calls.
    @GetMapping("/api/orders")
    public String listOrders() {
        return "[]";
    }
}
