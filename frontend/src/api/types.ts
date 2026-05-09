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

export interface ConversationSession {
  session_id: string;
  request_kind: "main" | "auxiliary" | "normal" | "unknown";
  turn_count: number;
  first_seen: number;
  last_seen: number;
  last_turn: LastTurn | null;
}

export interface Conversation {
  conversation_id: string;
  primary_session_id: string;
  main_session_id: string | null;
  session_ids: string[];
  sessions: ConversationSession[];
  total_turns: number;
  model: string;
  first_seen: number;
  last_seen: number;
  is_auxiliary_only: boolean;
  last_turn: LastTurn | null;
}

export interface ConversationsResponse {
  conversations: Conversation[];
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
  budget: {
    used_tokens: number;
    context_window: number;
    used_source: string;
    context_window_source: string;
  };
  analysis: {
    total_tokens: number;
    is_estimate: boolean;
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

export interface InspectorSystemBlock {
  index: number;
  text: string;
  tokens: number;
  cache_control: boolean;
  raw?: Record<string, unknown>;
}

export interface InspectorTool {
  name: string;
  tokens: number;
  cache_control: boolean;
  is_mcp: boolean;
  raw?: Record<string, unknown>;
}

export interface InspectorContentBlock {
  type: string;
  text?: string;
  name?: string;
  id?: string;
  input?: unknown;
  tool_use_id?: string;
  content?: string | unknown[];
  [key: string]: unknown;
}

export interface InspectorMessage {
  index: number;
  role: string;
  tokens: number;
  preview: string;
  content: string;
  blocks: InspectorContentBlock[];
  cache_control: boolean | null;
  raw: Record<string, unknown>;
}

export interface AppliedRecipeRef {
  recipe_id: string;
  source: string;
  apply_status: "applied" | "fallback_transparent" | "not_applied" | string;
  estimated_tokens_in: number;
  estimated_tokens_saved: number;
  changed_atoms: string[];
}

export interface RewriteDiff {
  original_tokens: number;
  rewritten_tokens: number;
  estimated_tokens_saved: number;
  per_atom_diff: ProposalDiffEntry[];
}

export interface InspectorMessageDiff {
  message_index: number;
  atom_id: string;
  level: LevelName;
  changed: boolean;
  original_tokens: number;
  rewritten_tokens: number;
}

export interface InspectorContextView {
  system: {
    tokens: number;
    blocks: InspectorSystemBlock[];
  };
  tools: InspectorTool[];
  messages: InspectorMessage[];
  current_message_index: number;
  raw_request: Record<string, unknown> | null;
}

export interface TurnMessagesResponse {
  turn_id: string;
  metadata: {
    format: string;
    model: string;
    stream: boolean;
    request_id: string;
    timestamp: number;
  };
  system: {
    tokens: number;
    blocks: InspectorSystemBlock[];
  };
  tools: InspectorTool[];
  messages: InspectorMessage[];
  current_message_index: number;
  raw_request: Record<string, unknown> | null;
  applied_recipe?: AppliedRecipeRef;
  rewrite_diff?: RewriteDiff | null;
  message_diffs?: InspectorMessageDiff[];
  rewritten_request?: Record<string, unknown> | null;
  rewritten_view?: InspectorContextView | null;
  rewrite_error?: {
    code: string;
    message: string;
  };
}

export interface AtomEntry {
  atom_id: string;
  content_hash: string;
  kind: string;
  position: number;
  json_paths: string[];
  tokens: number;
  available_levels: string[];
  summary_l1: string;
  protected: boolean;
}

export interface AtomsResponse {
  turn_id: string;
  request_id: string;
  session_id: string;
  format: string;
  model: string;
  atoms: AtomEntry[];
  totals: {
    atom_count: number;
    total_tokens: number;
  };
}

export interface CompactGroupEntry {
  group_id: string;
  kind: string;
  position: number;
  atom_ids: string[];
  tokens: number;
  summary_l1: string;
  protected: boolean;
}

export interface WorkspaceResponse {
  conversation_id: string;
  session_id: string;
  turn_id: string;
  request_id: string;
  format: string;
  model: string;
  atoms: AtomEntry[];
  compact_groups: CompactGroupEntry[];
  totals: {
    atom_count: number;
    group_count: number;
    total_tokens: number;
  };
}

export type LevelName = "L0_METADATA" | "L1_PREVIEW" | "L3_FULL" | "L4_STUB";

export interface ProposalDiffEntry {
  atom_id: string;
  level: LevelName;
  original_tokens: number;
  rewritten_tokens: number;
  changed: boolean;
}

export interface ProposalResponse {
  conversation_id: string;
  session_id: string;
  turn_id: string;
  request_id: string;
  format: string;
  model: string;
  policy: {
    threshold_hard: number;
    threshold_soft: number;
    context_window: number;
    usage_ratio: number;
    triggered: boolean;
  };
  recipe: {
    recipe_id: string;
    block_levels: Record<string, LevelName>;
    pinned_atoms: string[];
    operations: unknown[];
    metadata: {
      source: string;
      proposed_at: number;
      finalized_at: number | null;
      estimated_tokens_in: number;
      estimated_tokens_saved: number;
      apply_status: string;
    };
  };
  preview: {
    total_original_tokens: number;
    total_rewritten_tokens: number;
    estimated_tokens_saved: number;
    changed_atoms: string[];
    per_atom_diff: ProposalDiffEntry[];
  };
}

export interface PreviewResponse {
  turn_id: string;
  original_tokens: number;
  rewritten_tokens: number;
  estimated_tokens_saved: number;
  changed_atoms: string[];
  per_atom_diff: ProposalDiffEntry[];
  rewritten_request: Record<string, unknown>;
}

export interface PendingEntry {
  request_id: string;
  session_id: string;
  conversation_id: string | null;
  proposed_recipe_id: string;
  held_at: number;
  timeout_seconds: number;
  elapsed_seconds: number;
}

export interface PendingDetailResponse {
  request_id: string;
  session_id: string;
  conversation_id: string | null;
  format: string;
  model: string;
  held_at: number;
  elapsed_seconds: number;
  timeout_seconds: number;
  proposed_recipe: {
    recipe_id: string;
    block_levels: Record<string, LevelName>;
    metadata: {
      source: string;
      proposed_at: number;
      finalized_at: number | null;
      estimated_tokens_in: number;
      estimated_tokens_saved: number;
      apply_status: string;
    };
  };
  atoms: AtomEntry[];
  compact_groups: CompactGroupEntry[];
  preview: {
    total_original_tokens: number;
    total_rewritten_tokens: number;
    estimated_tokens_saved: number;
    per_atom_diff: ProposalDiffEntry[];
  } | null;
}

export interface ReleaseResponse {
  status: "released";
  request_id: string;
  recipe_id: string;
  action?: string;
}
