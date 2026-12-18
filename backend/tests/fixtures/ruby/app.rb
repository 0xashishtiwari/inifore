require "net/http"
require "faraday"

BASE_URL = "https://api.example.com"

def run
  uri = URI.parse("#{BASE_URL}/users")
  Net::HTTP.get(uri)
  conn = Faraday.new(url: "https://faraday.example.com")
  conn.get("/things")
  HTTParty.post("https://httparty.example.com/items")
end
