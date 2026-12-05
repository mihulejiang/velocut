import { cpSync, existsSync } from 'node:fs';
import path from 'node:path';
import { defineConfig, type Plugin } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

/** 在线演示构建（VITE_DEMO=true），发布到 GitHub Pages 的 /velocut/demo/。 */
const IS_DEMO = process.env.VITE_DEMO === 'true';

/** 把录制的接口响应和演示媒体随演示构建一起发布。 */
function demoDataPlugin(): Plugin {
  return {
    name: 'velocut-demo-data',
    apply: () => IS_DEMO,
    closeBundle() {
      const out = path.resolve(__dirname, 'dist-demo');
      cpSync(path.resolve(__dirname, 'demo/fixtures'), path.join(out, 'demo-data'), { recursive: true });
      const media = path.resolve(__dirname, 'demo/media');
      if (existsSync(media)) cpSync(media, path.join(out, 'media'), { recursive: true });
    },
  };
}

export default defineConfig({
  base: IS_DEMO ? process.env.DEMO_BASE ?? '/velocut/demo/' : '/',
  plugins: [react(), tailwindcss(), demoDataPlugin()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, 'src'),
    },
  },
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://127.0.0.1:8765',
      '/media': 'http://127.0.0.1:8765',
    },
  },
  build: {
    // 演示单独输出，避免覆盖本机服务使用的 web/。
    outDir: IS_DEMO ? 'dist-demo' : '../web',
    emptyOutDir: true,
    sourcemap: false,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes('node_modules')) return;
          if (
            id.includes('node_modules/@xyflow/') ||
            id.includes('node_modules/d3-') ||
            id.includes('node_modules/zustand/') ||
            id.includes('node_modules/classcat/')
          ) {
            return 'xyflow';
          }
          if (
            id.includes('node_modules/react/') ||
            id.includes('node_modules/react-dom/') ||
            id.includes('node_modules/scheduler/')
          ) {
            return 'react-vendor';
          }
          if (id.includes('node_modules/wavesurfer.js/')) {
            return 'wavesurfer';
          }
          if (id.includes('node_modules/lucide-react/')) {
            return 'lucide';
          }
        },
      },
    },
  },
});
