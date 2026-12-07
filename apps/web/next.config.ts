import type { NextConfig } from 'next';
const config: NextConfig = {
  poweredByHeader: false,
  // "JSON not valid" (26 Nov 2026): the dev proxy cut long synchronous actions at its 30 s default (a re-score with a
  // live judge took ~70 s), so the browser got a plain-text 500 although the action finished. 15 minutes covers the
  // longest action (episode timeout 600 s); the client also treats a cut answer as "may still have finished" (D-079).
  experimental: { proxyTimeout: 900_000 },
  async rewrites() {
    return [{ source: '/api/:path*', destination: 'http://127.0.0.1:8200/api/:path*' }];
  },
};
export default config;
