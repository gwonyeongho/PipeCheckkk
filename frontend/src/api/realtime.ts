export interface RealtimeConnection {
  connect(): void;
  disconnect(): void;
  subscribe(event: string, handler: (data: unknown) => void): () => void;
  emit(event: string, payload?: unknown): void;
}

// FastAPI WebSocket 경로와 메시지 envelope(type/event, data/payload)가
// 확정되면 브라우저 기본 WebSocket 기반 구현체를 추가한다.
