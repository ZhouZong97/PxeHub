import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
export default defineConfig({ plugins: [vue()], base: '/platform/', build: { outDir: '../app/platform_web', emptyOutDir: true } })
