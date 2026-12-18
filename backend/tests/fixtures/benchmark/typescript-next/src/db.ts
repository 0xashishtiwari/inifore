import { createClient } from '@supabase/supabase-js';

const supabase = createClient(process.env.SUPABASE_URL!, process.env.SUPABASE_ANON_KEY!);

export async function currentUser() {
  // Official SDK, actually invoked.
  const { data } = await supabase.auth.getUser();
  return data.user;
}

export async function listUses() {
  // Same service via direct REST with an env-configured base URL:
  // should consolidate into the Supabase integration above.
  const response = await fetch(
    `${process.env.NEXT_PUBLIC_SUPABASE_URL}/rest/v1/uses?select=*`,
  );
  return response.json();
}
