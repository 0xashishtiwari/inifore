require 'net/http'
require 'faraday'

class WeatherService
  BASE_URL = 'https://api.weather.example'

  def current
    # Direct HTTP via Net::HTTP.
    uri = URI.parse("#{BASE_URL}/current")
    Net::HTTP.get(uri)
  end

  def geocode(place)
    # Direct HTTP via Faraday with a configured base URL.
    conn = Faraday.new(url: 'https://api.maps.example')
    conn.get("/geocode?q=#{place}").body
  end

  def local_health
    # Local endpoint.
    Net::HTTP.get(URI.parse('http://localhost:3000/health'))
  end
end
