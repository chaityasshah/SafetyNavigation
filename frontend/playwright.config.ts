import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './tests',
  timeout: 65_000,
  expect: { timeout: 12_000 },
  workers: 1,
  use: {
    baseURL: process.env.SAFETYNAV_WEB ?? 'http://127.0.0.1:5173',
    channel: process.env.SAFETYNAV_BROWSER ?? 'msedge',
    reducedMotion: 'reduce',
    launchOptions: { args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'] },
  },
})
