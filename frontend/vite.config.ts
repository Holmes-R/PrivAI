import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'
import path from 'path'

// https://vitejs.dev/config/
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  // Django B2B backend origin for local development. Compose exposes the B2B
  // app on :8001, so run `VITE_API_TARGET=http://localhost:8001 npm run dev`
  // when developing against Compose.
  const apiTarget = env.VITE_API_TARGET || 'http://localhost:8000'
  return {
    // Django serves the built app at /app/ and the assets under /static/.
    base: mode === 'production' ? '/static/frontend/' : '/',
    plugins: [react()],
    resolve: {
      alias: {
        '@': path.resolve(__dirname, './src'),
      },
    },
    server: {
      port: 3000,
      proxy: {
        '/api': {
          target: apiTarget,
          changeOrigin: true,
        },
        '/media': {
          target: apiTarget,
          changeOrigin: true,
        },
      },
    },
    build: {
      outDir: '../backend/static/frontend',
      emptyOutDir: true,
      sourcemap: false,
    },
  }
})
