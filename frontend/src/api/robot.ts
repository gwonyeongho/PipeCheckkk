import type { ApiRobotStatus } from '../types/api';
import { apiRequest } from './client';

export function getRobotStatus(signal?: AbortSignal): Promise<ApiRobotStatus> {
  return apiRequest<ApiRobotStatus>('/robot/status', { signal });
}
