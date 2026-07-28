import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import path from 'path';
import fs from 'fs';
import {defineConfig} from 'vite';

const localMediaPlugin = () => ({
  name: 'local-media-and-capture',
  configureServer(server: any) {
    server.middlewares.use('/api/captures', (req: any, res: any, next: any) => {
      if (req.method !== 'POST') return next();

      const chunks: Buffer[] = [];
      req.on('data', (chunk: Buffer) => chunks.push(chunk));
      req.on('end', () => {
        try {
          const { image, capturedAt } = JSON.parse(Buffer.concat(chunks).toString('utf8'));
          const match = /^data:image\/png;base64,(.+)$/.exec(image || '');
          if (!match) throw new Error('PNG 이미지 데이터가 없습니다.');

          const stamp = String(capturedAt || Date.now()).replace(/[^0-9]/g, '').slice(0, 17);
          const filename = `manual_capture_${stamp || Date.now()}.png`;
          const outputDir = path.resolve(__dirname, 'find_images');
          fs.mkdirSync(outputDir, { recursive: true });
          fs.writeFileSync(path.join(outputDir, filename), Buffer.from(match[1], 'base64'));

          res.statusCode = 201;
          res.setHeader('Content-Type', 'application/json; charset=utf-8');
          res.end(JSON.stringify({ filename, url: `/local-media/find_images/${encodeURIComponent(filename)}` }));
        } catch (error) {
          res.statusCode = 400;
          res.setHeader('Content-Type', 'application/json; charset=utf-8');
          res.end(JSON.stringify({ error: error instanceof Error ? error.message : '캡처 저장 실패' }));
        }
      });
    });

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
    resolve: {
      alias: {
        '@': path.resolve(__dirname, '.'),
      },
    },
    server: {
      port: 3000,
      strictPort: true,
      proxy: {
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
