export interface HealthResponse {
  status: string;
  version: string;
  uptime_seconds: number;
  proxy_listening: string;
  upstream_default: string;
  store_path: string;
}

export interface LastTurn {
  request_id: string;
  input_tokens: number;
  output_tokens: number;
  cache_hit_ratio: number;
}

export interface Session {
  session_id: string;
  first_seen: number;
  last_seen: number;
  turn_count: number;
  fmt: string;
  model: string;
  last_turn: LastTurn | null;
}

export interface SessionsResponse {
  sessions: Session[];
  total_count: number;
}

export interface Turn {
  turn_id: string;
  turn_index: number;
  request_id: string;
  timestamp: number;
  duration_ms: number;
  model: string;
  input_tokens: number;
  output_tokens: number;
  status_code: number;
  cache_hit_ratio: number;
}

export interface TurnsResponse {
  session_id: string;
  turns: Turn[];
  has_more: boolean;
  next_before?: number;
}
