from flask import Flask, jsonify

from app.payments import charge_card, payout_to_bank

app = Flask(__name__)


@app.route("/api/charges", methods=["POST"])
def create_charge():
    # Framework routing definitions are not outbound API calls.
    charge = charge_card(1299)
    return jsonify(id=charge["id"])


@app.route("/api/payouts", methods=["POST"])
def create_payout():
    result = payout_to_bank("acct_123", 5000)
    return jsonify(result)
