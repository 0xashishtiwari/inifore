const sgMail = require('@sendgrid/mail');

sgMail.setApiKey(process.env.SENDGRID_API_KEY);

async function sendReceipt(email) {
  // Official SDK, actually invoked.
  await sgMail.send({ to: email, from: 'billing@acme.example', subject: 'Receipt' });
}

module.exports = { sendReceipt };
