const { LEGACY_DASHBOARD_ROUTES } = require('./legacy-routes');

// Sent with every page. SAMEORIGIN / frame-ancestors stop other sites from
// showing our pages (login, payment) inside their own.
const SECURITY_HEADERS = [
  { key: 'Strict-Transport-Security', value: 'max-age=31536000' },
  { key: 'X-Content-Type-Options', value: 'nosniff' },
  { key: 'X-Frame-Options', value: 'SAMEORIGIN' },
  { key: 'Content-Security-Policy', value: "frame-ancestors 'self'" },
  { key: 'Referrer-Policy', value: 'strict-origin-when-cross-origin' },
];

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,

  // Only import the icons/components actually used instead of whole barrels —
  // trims first-load JS on every page that uses lucide-react or recharts.
  experimental: {
    optimizePackageImports: ['lucide-react', 'recharts'],
  },

  // Turns off /_next/image. The image optimizer in Next 14 has remote code
  // execution bugs that are only fixed in Next 15, and we host it ourselves.
  // Only a few logos use next/image, so they are served as they are.
  images: { unoptimized: true },

  // Don't advertise the framework (X-Powered-By).
  poweredByHeader: false,

  typescript: {
    ignoreBuildErrors: true
  },

  // Short legal URLs. TikTok's app review (and most third-party developer
  // portals) ask for https://<domain>/terms and https://<domain>/privacy.
  // The documents live at the bilingual routes below; the English page is
  // the landing one for reviewers and carries a toggle to the BM version.
  // Redirects run before middleware, so these resolve on binaapp.my and
  // www.binaapp.my alike (Vercel serves both domains from this project).
  async redirects() {
    return [
      { source: '/terms', destination: '/terms-of-service', permanent: true },
      { source: '/privacy', destination: '/privacy-policy', permanent: true },
      { source: '/terma', destination: '/terma-perkhidmatan', permanent: true },
      { source: '/privasi', destination: '/polisi-privasi', permanent: true },
      // /auth/login never existed as a page; several pages linked to it.
      // Kept so an old link or bookmark lands on the real login page.
      { source: '/auth/login', destination: '/login', permanent: false },
      // Old dashboard routes (the mobile drawer used to link to them).
      ...Object.entries(LEGACY_DASHBOARD_ROUTES).map(([source, destination]) => ({
        source, destination, permanent: false,
      })),
    ];
  },

  // Proxy API through Vercel to fix mobile CORS issues
  async rewrites() {
    return [
      {
        source: '/backend/:path*',
        destination: 'https://binaapp-backend.onrender.com/:path*',
      },
      // TikTok photo posts are PULL_FROM_URL only, from a URL prefix verified
      // in the TikTok developer portal. Staged photos are served from our own
      // domain at /api/tiktok/media/<key> and proxied to the backend here
      // (a rewrite, not a route handler, so Vercel's 4.5 MB function body
      // limit does not apply). Verify the prefix
      // https://www.binaapp.my/api/tiktok/media/ in the TikTok portal.
      {
        source: '/api/tiktok/media/:key',
        destination: 'https://binaapp-backend.onrender.com/api/v1/social/tiktok/media/:key',
      },
      // Malay language route alias
      {
        source: '/daftar',
        destination: '/register',
      },
    ];
  },

  // Headers for PWA manifests and service workers
  async headers() {
    return [
      { source: '/:path*', headers: SECURITY_HEADERS },
      // Set NOINDEX=1 on test copies so search engines ignore them.
      ...(process.env.NOINDEX === '1'
        ? [{ source: '/:path*', headers: [{ key: 'X-Robots-Tag', value: 'noindex, nofollow' }] }]
        : []),
      // Landing page pictures and clips. Next serves public/ with max-age=0, so
      // every visit downloaded or rechecked them. A replaced file takes up to a
      // week to reach returning visitors; give it a new name to show it at once.
      {
        source: '/:dir(hero|showcase|screenshots)/:file*',
        headers: [{ key: 'Cache-Control', value: 'public, max-age=604800' }],
      },
      {
        source: '/manifest.json',
        headers: [
          { key: 'Content-Type', value: 'application/manifest+json' },
          { key: 'Cache-Control', value: 'public, max-age=0, must-revalidate' },
        ],
      },
      {
        source: '/rider/manifest.json',
        headers: [
          { key: 'Content-Type', value: 'application/manifest+json' },
          { key: 'Cache-Control', value: 'public, max-age=0, must-revalidate' },
        ],
      },
      {
        source: '/sw.js',
        headers: [
          { key: 'Content-Type', value: 'application/javascript' },
          { key: 'Cache-Control', value: 'no-cache, no-store, must-revalidate' },
          { key: 'Service-Worker-Allowed', value: '/' },
        ],
      },
      {
        source: '/rider/sw.js',
        headers: [
          { key: 'Content-Type', value: 'application/javascript' },
          { key: 'Cache-Control', value: 'no-cache, no-store, must-revalidate' },
          { key: 'Service-Worker-Allowed', value: '/rider' },
        ],
      },
    ];
  },
}

module.exports = nextConfig
