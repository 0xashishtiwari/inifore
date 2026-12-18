package com.acme;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestTemplate;
import org.springframework.web.reactive.function.client.WebClient;

@Component
public class PaymentsClient {
    private static final String BANK_BASE = "https://api.bizbank.example";

    private final RestTemplate restTemplate = new RestTemplate();
    private final WebClient webClient = WebClient.create("https://api.bizbank.example");

    public String payoutViaRestTemplate() {
        // Direct HTTP via Spring RestTemplate.
        return restTemplate.postForObject(BANK_BASE + "/v1/payouts", null, String.class);
    }

    public String chargesViaHttpClient() throws Exception {
        // Direct HTTP via java.net.http.HttpClient (same host family).
        HttpClient client = HttpClient.newHttpClient();
        HttpRequest request = HttpRequest.newBuilder()
                .uri(URI.create("https://api.bizbank.example/v1/charges"))
                .GET()
                .build();
        return client.send(request, null).body().toString();
    }

    public String accountViaWebClient() {
        // Direct HTTP via WebFlux WebClient.
        return webClient.get().uri("/v1/account").retrieve().bodyToMono(String.class).block();
    }
}
