import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Do NOT let Next.js strip or add trailing slashes to URLs — Django's
  // CommonMiddleware requires them and will 500 on a POST if they are missing.
  trailingSlash: false,
  skipTrailingSlashRedirect: true,

  async rewrites() {
    // NEXT_PUBLIC_API_URL is a relative path used by the browser (/api/v1).
    // The rewrite destination must be an absolute URL pointing at Django.
    // Use the server-side BACKEND_URL var in production; default to localhost
    // for local development.
    const backendOrigin =
      process.env.BACKEND_URL ?? "http://localhost:8000";

    // Running labs can live in lab worker processes (Django's LAB_WORKERS):
    // worker i listens on LAB_WORKER_PORT_BASE + i, on the backend's host,
    // and its labs' ids start "w<i>-".  Requests for such a lab go straight
    // to its worker.  Rules for up to MAX_LAB_WORKERS workers are always
    // there; with no workers no lab id matches them.
    const MAX_LAB_WORKERS = 16;
    const portBase = Number(process.env.LAB_WORKER_PORT_BASE ?? 8101);
    const workerOrigin = (i: number) => {
      const url = new URL(backendOrigin);
      url.port = String(portBase + i);
      return url.origin;
    };
    const labWorkerRules = Array.from({ length: MAX_LAB_WORKERS }, (_, i) => [
      {
        source: `/api/v1/labs/simulations/:sid(w${i}-[^/]+)/:path*/`,
        destination: `${workerOrigin(i)}/api/v1/labs/simulations/:sid/:path*/`,
      },
      {
        source: `/api/v1/labs/simulations/:sid(w${i}-[^/]+)/`,
        destination: `${workerOrigin(i)}/api/v1/labs/simulations/:sid/`,
      },
    ]).flat();

    return [
      ...labWorkerRules,
      // Proxy /api/... including the trailing slash Django requires.
      // The :path* wildcard preserves whatever the client sends verbatim.
      {
        source: "/api/:path*/",
        destination: `${backendOrigin}/api/:path*/`,
      },
      {
        source: "/api/:path*",
        destination: `${backendOrigin}/api/:path*`,
      },
    ];
  },
};

export default nextConfig;
