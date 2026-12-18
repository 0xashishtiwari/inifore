const axios = require('axios');

const client = axios.create({ baseURL: 'https://inventory.example.com' });

module.exports = { client };
