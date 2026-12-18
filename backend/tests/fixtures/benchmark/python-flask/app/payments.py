import os

import requests
import stripe

stripe.api_key = os.getenv("STRIPE_SECRET_KEY")


def charge_card(amount_cents: int) -> dict:
    # Official SDK, actually invoked.
    return stripe.Charge.create(amount=amount_cents, currency="usd")


def payout_to_bank(bank_account: str, amount_cents: int) -> dict:
    # Direct HTTP to a custom external API (no SDK).
    response = requests.post(
        "https://api.bank.example/v1/payouts",
        json={"account": bank_account, "amount": amount_cents},
        timeout=10,
    )
    response.raise_for_status()
    return response.json()


def list_orders() -> dict:
    # Dynamic base URL from the environment: destination unresolvable.
    base = os.getenv("ORDERS_SERVICE_URL")
    response = requests.get(f"{base}/orders", timeout=10)
    return response.json()


def health_check() -> bool:
    # Local development endpoint.
    return requests.get("http://localhost:5000/health", timeout=2).ok
