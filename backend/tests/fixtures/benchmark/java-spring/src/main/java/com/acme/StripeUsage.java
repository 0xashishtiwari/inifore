package com.acme;

import com.stripe.Stripe;
import com.stripe.model.Charge;
import java.util.HashMap;
import java.util.Map;

public class StripeUsage {
    public void chargeCard() throws Exception {
        Stripe.apiKey = "sk_test_123";
        Map<String, Object> params = new HashMap<>();
        params.put("amount", 100);
        // Official SDK static API, actually invoked.
        Charge.create(params);
    }
}
