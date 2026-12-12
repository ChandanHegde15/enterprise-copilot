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
  build: {
    rolldownOptions: {
      output: {
        // Libraries in their own chunks: smaller entry file, and they stay cached across deploys.
        codeSplitting: {
          groups: [
            { name: 'react', test: /node_modules[\\/](react|react-dom|scheduler|react-router)[\\/]/ },
            { name: 'radix', test: /node_modules[\\/](@radix-ui|radix-ui)[\\/]/ },
            // Not Anthropic's SDK: it is imported dynamically, only when a visitor chooses Anthropic.
            { name: 'vendor', test: /node_modules[\\/](?!@anthropic-ai[\\/])/ },
          ],
        },
      },
    },
  },
})
