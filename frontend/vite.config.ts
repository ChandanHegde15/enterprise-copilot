import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The browser only talks to this origin: /api is proxied to the FastAPI backend, so the
// session cookie stays first-party (production does the same with a Vercel rewrite).
const API_TARGET = process.env.API_TARGET ?? 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    proxy: { '/api': { target: API_TARGET } },
  },
  preview: { host: '127.0.0.1', port: 4173, proxy: { '/api': { target: API_TARGET } } },
})
