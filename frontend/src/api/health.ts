import type { ApiHealth } from '../types/api';
import { apiRequest } from './client';

export function getHealth(signal?: AbortSignal): Promise<ApiHealth> {
  return apiRequest<ApiHealth>('/health', { signal });
}
