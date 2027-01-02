import { createClient } from '@supabase/supabase-js'

const supabaseUrl = process.env.NEXT_PUBLIC_SUPABASE_URL!
const supabaseServiceKey = process.env.SUPABASE_SERVICE_ROLE_KEY!

// Server-side only - uses service role key to bypass RLS
//
// Next.js keeps the answers of GET fetches in its data cache, and the
// Supabase client reads through fetch. Left alone, every tab kept showing
// the rows from the first read after a deploy (new sign-ups never showed
// up in Users). Every read asks the database again.
export const supabaseAdmin = createClient(supabaseUrl, supabaseServiceKey, {
  global: {
    fetch: (input, init) => fetch(input, { ...init, cache: 'no-store' }),
  },
  auth: {
    autoRefreshToken: false,
    persistSession: false,
  },
})
