import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The browser only talks to this server, so the API needs no CORS setup.
// changeOrigin makes the API build short links with its own address.
const proxy = {
  '/api': { target: process.env.API_URL ?? 'http://127.0.0.1:8000', changeOrigin: true },
}

export default defineConfig({
  plugins: [react()],
  server: { proxy },
  preview: { proxy },
})
