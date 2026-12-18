using System;
using System.Net.Http;
using System.Threading.Tasks;

class Program
{
    private const string BaseUrl = "https://api.example.com";

    async Task Run()
    {
        var client = new HttpClient();
        await client.GetAsync(BaseUrl + "/users");
        var message = new HttpRequestMessage(HttpMethod.Post, "https://api.example.com/items");
        await client.SendAsync(message);
        var rest = new RestClient("https://restsharp.example.com");
        var request = new RestRequest("https://restsharp.example.com/things", Method.Put);
        await rest.ExecuteAsync(request);
    }
}
