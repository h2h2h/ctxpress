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

export interface TurnDetail {
  turn_id: string;
  session_id: string;
  turn_index: number;
  format: string;
  model: string;
  stream: boolean;
  analysis: {
    total_tokens: number;
    system_tokens: number;
    tool_definitions_tokens: number;
    history_messages_tokens: number;
    current_message_tokens: number;
    history_message_count?: number;
    cache_hint: {
      creation_blocks: number;
      read_blocks: number;
    };
  };
  usage: {
    input_tokens: number;
    output_tokens: number;
    cache_creation_input_tokens: number;
    cache_read_input_tokens: number;
  };
}

export interface WsMessage {
  type: string;
  data?: Record<string, unknown>;
}

export interface InspectorMessage {
  index: number;
  role: string;
  tokens: number;
  preview: string;
  content: string;
  cache_control: boolean | null;
}

export interface TurnMessagesResponse {
  turn_id: string;
  system: {
    tokens: number;
    preview: string;
    cache_control: boolean | null;
  };
  tools: unknown[];
  messages: InspectorMessage[];
  current_message_index: number;
}
