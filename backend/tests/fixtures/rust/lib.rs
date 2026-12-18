pub async fn load() {
    let client = reqwest::Client::new();
    let _ = client.get("https://rust.example.com/users").send().await;
}
