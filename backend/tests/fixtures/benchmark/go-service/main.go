package main

import (
	"io"
	"net/http"
	"os"

	"github.com/gorilla/mux"
)

func currentWeather() string {
	// Direct HTTP via net/http.
	resp, _ := http.Get("https://api.weather.example/current")
	defer resp.Body.Close()
	body, _ := io.ReadAll(resp.Body)
	return string(body)
}

func listOrders() string {
	// Dynamic base URL from the environment: destination unresolvable.
	base := os.Getenv("ORDERS_SERVICE_URL")
	resp, _ := http.Get(base + "/orders")
	defer resp.Body.Close()
	body, _ := io.ReadAll(resp.Body)
	return string(body)
}

func selfHealth() bool {
	// Local endpoint.
	resp, err := http.Get("http://localhost:8080/healthz")
	return err == nil && resp.StatusCode == http.StatusOK
}

func main() {
	router := mux.NewRouter()
	// Framework route registrations: not outbound calls.
	router.HandleFunc("/weather", func(w http.ResponseWriter, r *http.Request) {
		w.Write([]byte(currentWeather()))
	}).Methods("GET")
	_ = router
}
