import axios from "axios";
import { API_BASE_URL } from "./config";
export const client = axios.create({ baseURL: API_BASE_URL });
export function send(url: string) {
  return client.post(url);
}
