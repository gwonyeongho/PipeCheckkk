import type { ApiOperator, ApiPageResponse, ApiRobot } from '../types/api';
import { apiRequest } from './client';
import { normalizeListResponse } from './sessions';

export async function getOperators(signal?: AbortSignal): Promise<ApiOperator[]> {
  const response = await apiRequest<ApiOperator[] | ApiPageResponse<ApiOperator>>(
    '/operators',
    { signal },
  );
  return normalizeListResponse(response);
}

export async function getRobots(signal?: AbortSignal): Promise<ApiRobot[]> {
  const response = await apiRequest<ApiRobot[] | ApiPageResponse<ApiRobot>>(
    '/robots',
    { signal },
  );
  return normalizeListResponse(response);
}
