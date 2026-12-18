import { client } from "./client";
client.get("/v2/payments");
import * as requestService from "./client";
requestService.send("/v2/refunds");
const runtimeUrl = process.env.PAYMENT_ENDPOINT;
fetch(runtimeUrl);
