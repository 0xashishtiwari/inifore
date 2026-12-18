import os

import httpx
import requests as req
from openai import OpenAI

BASE_URL = "https://api.example.com"
USERS_API_URL = "https://api.example.com/v1/users"
UNUSED_API_URL = "https://unused.example.com/status"


def load_users():
    return req.get(BASE_URL + "/users")


def create_item():
    return req.post(f"{BASE_URL}/items", json={"name": "x"})


def load_direct():
    return httpx.get("https://direct.example.com/things")


def load_with_client():
    client = httpx.Client(base_url=BASE_URL)
    return client.delete("/v1/things/1")


def load_dynamic():
    return req.get(os.getenv("DYNAMIC_URL"))


def load_unknown(url):
    return req.get(url, headers={"Authorization": "Bearer super-secret-token-value"})


def ask_ai():
    client = OpenAI()
    return client.chat.completions.create(model="gpt-test", messages=[])
