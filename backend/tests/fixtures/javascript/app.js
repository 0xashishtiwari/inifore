import axios from "axios";
import OpenAI from "openai";

const apiClient = axios.create({ baseURL: "https://api.example.com" });
const BASE_URL = "https://api.example.com";
const UNUSED_API_URL = "https://unused.example.com/health";

export async function loadUsers() {
  return apiClient.get("/users");
}

export async function createThing() {
  return fetch("https://direct.example.com/things", { method: "POST" });
}

export async function loadScoped() {
  return fetch(`${BASE_URL}/scoped`);
}

export async function loadDynamic(computeUrl) {
  return fetch(computeUrl());
}

export async function askAI() {
  const openai = new OpenAI();
  return openai.chat.completions.create({ model: "gpt-test" });
}
