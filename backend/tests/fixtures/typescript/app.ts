import axios from "axios";
import type { AxiosInstance } from "axios";

const client: AxiosInstance = axios.create({
  baseURL: "https://api.example.com",
});

export async function loadUsers(): Promise<void> {
  await axios.get("https://api.example.com/users");
  await client.put("/v1/users/1", { name: "x" });
  await fetch(`${process.env.API_BASE_URL}/items`);
}
