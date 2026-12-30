/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Optional override for the router basename (default: /app in builds, / in dev). */
  readonly VITE_APP_BASENAME?: string
  /** Optional B2B backend origin for the Vite dev server proxy. */
  readonly VITE_API_TARGET?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
