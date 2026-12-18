package main

import "net/http"

const baseURL = "https://api.example.com"

func main() {
	resp, _ := http.Get(baseURL + "/users")
	_ = resp
	req, _ := http.NewRequest("POST", "https://api.example.com/items", nil)
	_ = req
	client := resty.New()
	client.SetBaseURL("https://resty.example.com")
	_ = client.R().Get("/things")
}
