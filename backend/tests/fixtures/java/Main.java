import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;

public class Main {
    private static final String BASE_URL = "https://api.example.com";

    public void run() throws Exception {
        HttpClient client = HttpClient.newHttpClient();
        HttpRequest request = HttpRequest.newBuilder()
                .uri(URI.create(BASE_URL + "/users"))
                .GET()
                .build();
        var response = client.send(request, null);
        var users = restTemplate.getForObject(BASE_URL + "/items", String.class);
        var okRequest = new Request.Builder().url("https://okhttp.example.com/ping").build();
        webClient.get().uri("https://webclient.example.com/things").retrieve();
    }

    interface Api {
        @GET("users")
        Object users();
    }
}
