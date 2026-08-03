import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import path from 'path';
import fs from 'fs';
import {defineConfig} from 'vite';

const localMediaPlugin = () => ({
  name: 'local-media-and-capture',
  configureServer(server: any) {
    server.middlewares.use('/local-media', (req: any, res: any, next: any) => {
      const parts = decodeURIComponent((req.url || '').split('?')[0]).split('/').filter(Boolean);
      if (parts.length !== 2 || !['images', 'find_images'].includes(parts[0])) return next();

      const baseDir = path.resolve(__dirname, parts[0]);
      const filePath = path.resolve(baseDir, parts[1]);
      if (!filePath.startsWith(`${baseDir}${path.sep}`) || !fs.existsSync(filePath)) return next();

      const ext = path.extname(filePath).toLowerCase();
      const contentTypes: Record<string, string> = {
        '.mp4': 'video/mp4', '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp'
      };
      res.setHeader('Content-Type', contentTypes[ext] || 'application/octet-stream');
      fs.createReadStream(filePath).pipe(res);
    });
  },
});

export default defineConfig(() => {
  return {
    plugins: [react(), tailwindcss(), localMediaPlugin()],
    // maplibre-gl 은 사전번들(esbuild)을 거치면 내부 웹워커가 죽어서 GeoJSON
    // 소스가 영영 로드되지 않습니다 (레이어는 있는데 타일이 0개). 원본 ESM 을
    // 그대로 서빙하면 정상. 프로덕션 빌드(rollup)는 영향 없습니다.
    optimizeDeps: { exclude: ['maplibre-gl'] },
    resolve: {
      alias: {
        '@': path.resolve(__dirname, '.'),
      },
    },
    server: {
      port: 3000,
      strictPort: true,
      proxy: {
        // 우선순위 API — 배포 서버에 아직 없어 로컬 cloud_api 로 보냅니다.
        // (3차 배포 후 이 블록을 지우면 아래 기본 프록시를 타게 됩니다)
        '/backend-api/priority': {
          target: 'http://127.0.0.1:8100',
          changeOrigin: true,
          rewrite: (requestPath) =>
            requestPath.replace(/^\/backend-api/, '/api'),
        },
        '/backend-api': {
          target: 'https://i15c102.p.ssafy.io',
          changeOrigin: true,
          secure: true,
          rewrite: (requestPath) =>
            requestPath.replace(/^\/backend-api/, '/api'),
        },
      },
      // HMR is disabled in AI Studio via DISABLE_HMR env var.
      // Do not modifyâfile watching is disabled to prevent flickering during agent edits.
      hmr: process.env.DISABLE_HMR !== 'true',
      // Disable file watching when DISABLE_HMR is true to save CPU during agent edits.
      watch: process.env.DISABLE_HMR === 'true' ? null : {},
    },
  };
});
