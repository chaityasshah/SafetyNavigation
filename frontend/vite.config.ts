import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

const proxy = {
  '/api': process.env.SAFETYNAV_API ?? 'http://127.0.0.1:8000',
}

export default defineConfig({
  plugins: [react()],
  server: { proxy, port: 5173, strictPort: true },
  preview: { proxy },
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (/[/\\]node_modules[/\\]maplibre-gl[/\\]/.test(id)) return 'maplibre'
          if (/[/\\]node_modules[/\\](react|react-dom|scheduler)[/\\]/.test(id)) return 'react'
        },
      },
    },
  },
})
