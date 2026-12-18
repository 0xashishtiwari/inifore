import { Resend } from 'resend';

const resend = new Resend(process.env.RESEND_API_KEY);

export async function sendContactEmail(to: string) {
  // Official SDK, actually invoked.
  return resend.emails.send({ from: 'site@acme.example', to, subject: 'Hello' });
}
