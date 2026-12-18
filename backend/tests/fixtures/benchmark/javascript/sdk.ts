import AcmePay from "acme-pay-sdk";
const pay = new AcmePay({ token: process.env.ACME_KEY });
pay.products.list();
