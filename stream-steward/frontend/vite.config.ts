import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import path from 'node:path'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5176,
    proxy: {
      '/api': 'http://127.0.0.1:8770',
    },
  },
  build: {
    outDir: path.resolve(__dirname, '../src/stream_steward/web_dist'),
    emptyOutDir: true,
    sourcemap: false,
  },
})
