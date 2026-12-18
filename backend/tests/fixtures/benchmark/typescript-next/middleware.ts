import { cookies } from 'next/headers';
import { createClient } from '@supabase/supabase-js';

const supabase = createClient(process.env.SUPABASE_URL!, process.env.SUPABASE_ANON_KEY!);

export async function middleware() {
  const store = cookies();
  store.set('session', 'abc');
  const { data } = await supabase.auth.getUser();
  return data.user;
}
