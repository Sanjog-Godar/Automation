import { NextResponse } from 'next/server';
import type { NextRequest } from 'next/server';

// Simple auth middleware based on our own login cookie.
// We treat presence of `sb-access-token` as "logged in".
export function middleware(req: NextRequest) {
  const { pathname } = req.nextUrl;

  // Handle CORS preflight requests for /api routes
  if (req.method === 'OPTIONS' && pathname.startsWith('/api')) {
    return new NextResponse(null, {
      status: 204,
      headers: {
        'Access-Control-Allow-Origin': '*',
        'Access-Control-Allow-Methods': 'GET,POST,PUT,PATCH,DELETE,OPTIONS',
        'Access-Control-Allow-Headers': 'Content-Type, Authorization, X-Requested-With, Accept',
      },
    });
  }

  const isPublicAsset =
    pathname === '/version.json' ||
    pathname === '/bolero-attendance.apk' ||
    pathname === '/bolero.png';

  if (isPublicAsset) {
    return NextResponse.next();
  }

  const isLoginPage = pathname === '/login';
  const hasAuthCookie = req.cookies.has('sb-access-token');

  // Not logged in and trying to access any protected route -> go to /login
  if (!hasAuthCookie && !isLoginPage) {
    return NextResponse.redirect(new URL('/login', req.url));
  }

  // Already logged in and trying to access /login -> go to home
  if (hasAuthCookie && isLoginPage) {
    return NextResponse.redirect(new URL('/', req.url));
  }

  return NextResponse.next();
}

export const config = {
  matcher: ['/((?!api|_next/static|_next/image|favicon.ico|version.json|bolero-attendance.apk|bolero.png).*)'],
};
