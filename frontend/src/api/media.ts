import { API_ORIGIN } from './client';

export function resolveMediaUrl(path: string): string {
  if (/^(https?:|data:)/i.test(path)) return path;
  const normalizedPath = path.startsWith('/') ? path : `/${path}`;
  return `${API_ORIGIN}${normalizedPath}`;
}

// TODO: FastAPI에 reconstruction 조회 API가 확정되면 별도 API 모듈을 구현한다.
