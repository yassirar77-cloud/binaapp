import { createRouteHandlerClient } from '@supabase/auth-helpers-nextjs';
import { cookies } from 'next/headers';
import { NextResponse } from 'next/server';

export async function GET(request: Request) {
  const requestUrl = new URL(request.url);
  const code = requestUrl.searchParams.get('code');

  if (code) {
    const cookieStore = cookies();
    const supabase = createRouteHandlerClient({ cookies: () => cookieStore });
    await supabase.auth.exchangeCodeForSession(code);
  }

  // Redirect to profile page after confirmation. The Location is relative
  // because behind a proxy (Render) request.url carries the server's own
  // localhost address, not the public host.
  return new NextResponse(null, { status: 307, headers: { Location: '/profile' } });
}
