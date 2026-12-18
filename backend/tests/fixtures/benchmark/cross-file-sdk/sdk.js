import AcmePay from "acme-pay-sdk";
const client = new AcmePay({ token: process.env.ACME_KEY });
client.payments.create({});
