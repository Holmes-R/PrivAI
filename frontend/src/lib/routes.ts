/**
 * Router basename shared by the production build and local Vite development.
 *
 * Django serves the built SPA under `/app/` while Vite's production asset base
 * is `/static/frontend/`. The dev server serves the app at `/`. Both accept an
 * explicit `VITE_APP_BASENAME` override for unusual mounts.
 */
const configured = import.meta.env.VITE_APP_BASENAME ?? (import.meta.env.PROD ? '/app' : '/')

export const ROUTER_BASENAME = configured.replace(/\/+$/, '') || '/'
