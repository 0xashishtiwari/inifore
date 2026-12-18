const express = require('express');
const { sendReceipt } = require('./mail');

const app = express();

// Framework route registrations: not outbound API calls.
app.get('/users', (req, res) => {
  res.json([]);
});

app.post('/receipts', async (req, res) => {
  await sendReceipt(req.body.email);
  res.status(202).json({ queued: true });
});

async function selfHealth() {
  // Same-origin/internal call.
  const response = await fetch('/api/internal/health');
  return response.ok;
}

app.listen(3000);
module.exports = { app, selfHealth };
