const { client } = require('./http-client');

async function listItems() {
  // Direct HTTP through a cross-file axios instance.
  const response = await client.get('/v1/items');
  return response.data;
}

async function notifyProvider(message) {
  const axios = require('axios');
  // A second service using the same HTTP library (axios).
  return axios.post('https://mail.provider.example/v3/messages', { message });
}

module.exports = { listItems, notifyProvider };
