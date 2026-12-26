import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// En développement, /api est proxifié vers la gateway locale
// (`pydocgen serve` sur le port 8000). En production (image Docker),
// c'est nginx qui joue ce rôle — mêmes URLs pour le code applicatif.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        rewrite: (p) => p.replace(/^\/api/, ''),
      },
    },
  },
})
