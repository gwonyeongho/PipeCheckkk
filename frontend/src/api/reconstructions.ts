import type {
  ApiPageResponse,
  ApiReconstruction,
  ReconstructionCreate,
  ReconstructionUpdate,
} from '../types/api';
import { apiRequest } from './client';
import { normalizeListResponse } from './sessions';

export async function getReconstructions(
  sessionId: number,
  signal?: AbortSignal,
): Promise<ApiReconstruction[]> {
  const response = await apiRequest<
    ApiReconstruction[] | ApiPageResponse<ApiReconstruction>
  >(`/sessions/${String(sessionId)}/reconstructions`, { signal });
  return normalizeListResponse(response);
}

export function startReconstruction(
  sessionId: number,
  request: ReconstructionCreate,
  signal?: AbortSignal,
): Promise<ApiReconstruction> {
  return apiRequest(`/sessions/${String(sessionId)}/reconstructions`, {
    method: 'POST',
    body: JSON.stringify(request),
    signal,
  });
}

export function updateReconstruction(
  reconstructionId: number,
  request: ReconstructionUpdate,
  signal?: AbortSignal,
): Promise<ApiReconstruction> {
  return apiRequest(`/reconstructions/${String(reconstructionId)}`, {
    method: 'PATCH',
    body: JSON.stringify(request),
    signal,
  });
}
