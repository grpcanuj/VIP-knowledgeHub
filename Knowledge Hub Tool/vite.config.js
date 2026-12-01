import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'
import { copyFileSync, existsSync, watchFile } from 'node:fs'
import { fileURLToPath } from 'node:url'

const PIPELINE_OUTPUT = fileURLToPath(
  new URL('../Knowledge_Hub_Build_Pipeline_4/output/exampleData.generated.js', import.meta.url)
)
const APP_COPY = fileURLToPath(new URL('./src/data/exampleData.generated.js', import.meta.url))

// Keeps src/data/exampleData.generated.js in sync with the pipeline's compiled
// output (compile_knowledge_hub.py). Runs on dev start, build, and whenever the
// pipeline output changes while the dev server is running.
function syncPipelineData() {
  const sync = () => {
    if (existsSync(PIPELINE_OUTPUT)) copyFileSync(PIPELINE_OUTPUT, APP_COPY)
  }
  return {
    name: 'sync-pipeline-data',
    buildStart: sync,
    configureServer() {
      sync()
      watchFile(PIPELINE_OUTPUT, { interval: 500 }, sync)
    },
  }
}

// https://vite.dev/config/
// base: './' so the built dist/index.html can be opened directly via file://
// (double-click) as well as served from any static host/subpath.
// server.port pinned to 5173 (Tower 4 is on 5174) so both pilot mockups can
// run side by side without a port clash.
export default defineConfig({
  base: './',
  plugins: [syncPipelineData(), react()],
  server: {
    port: 5173,
  },
})
