/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Optional BenchBackend session token (must match the daemon's TESSERA_API_TOKEN). */
  readonly VITE_TESSERA_API_TOKEN?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
