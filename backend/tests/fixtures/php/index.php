<?php

$client = new Client();
$baseUrl = "https://api.example.com";

function loadUsers($client, $baseUrl) {
    return $client->get($baseUrl . "/users");
}

function createThing() {
    return Http::post("https://api.example.com/items", []);
}

function loadCurl() {
    $ch = curl_init("https://curl.example.com/things");
    return $ch;
}

function loadCurlOptions() {
    $ch2 = curl_init();
    curl_setopt($ch2, CURLOPT_URL, "https://curl.example.com/options");
    return $ch2;
}
