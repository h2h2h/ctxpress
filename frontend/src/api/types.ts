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

export interface PipelineStageEntry {
  stage: string;
  status: string;
  ok: boolean;
  reason?: string | null;
}

export interface PipelineAssemblyItem {
  card_id?: string | null;
  card_kind?: string | null;
  depth?: string | null;
  placement?: string | null;
  token_cost?: number | null;
  reason?: string | null;
}

export interface PipelineTrace {
  version?: string;
  request_id?: string;
  session_id?: string;
  stages?: PipelineStageEntry[];
  canonicalization?: Record<string, unknown>;
  memory?: Record<string, unknown>;
  retrieval?: {
    status?: string;
    query_text_hash?: string | null;
    query_embedding_model?: string | null;
    candidate_card_count?: number;
    retrieved_event_count?: number;
    fallback_reason?: string | null;
    reason?: string | null;
    trace?: Record<string, unknown>;
    top_cards?: Record<string, unknown>[];
  };
  assembly?: {
    status?: string;
    plan_id?: string | null;
    mode?: string | null;
    budget?: Record<string, unknown>;
    item_count?: number;
    selected_item_count?: number;
    selected_tokens?: number;
    items?: PipelineAssemblyItem[];
    decision_trace?: Record<string, unknown>[];
    reason?: string | null;
  };
  materialization?: {
    status?: string;
    materialized_payload_id?: string | null;
    plan_id?: string | null;
    provider_format?: string | null;
    token_estimate?: number | null;
    diff_summary?: Record<string, unknown>;
    changed_paths?: string[];
    changed_blocks?: string[];
    validation?: Record<string, unknown>;
    fallback?: Record<string, unknown>;
    manifest_plan?: Record<string, unknown>;
    payload_hash?: string | null;
    reason?: string | null;
  };
}

export interface TurnContextInspectorResponse {
  turn_id: string;
  request_id: string;
  session_id: string;
  conversation_id: string | null;
  provider_format: string;
  model: string;
  stream: boolean;
  timestamp: number;
  raw_state: "available" | "raw_request_unavailable" | "redacted" | string;
  wire_view: {
    system: {
      tokens: number;
      blocks: Array<{
        index: number;
        tokens: number;
        cache_control: boolean;
        preview: string;
        raw_ref: string | null;
      }>;
    };
    tools: Array<{
      name: string;
      tokens: number;
      cache_control: boolean;
      is_mcp: boolean;
      raw_ref: string | null;
    }>;
    messages: Array<{
      index: number;
      role: string;
      tokens: number;
      preview: string;
      cache_control: boolean;
      raw_ref: string | null;
    }>;
    metadata: Record<string, unknown>;
  };
  composition: Record<string, unknown>;
  block_overlay: Record<string, unknown>;
  rewrite_view: {
    rewrite_state:
      | "none"
      | "rewritten"
      | "rewrite_unavailable"
      | "fallback_transparent"
      | string;
    applied_plan_id: string | null;
    materialized_payload_id: string | null;
    original_tokens: number;
    rewritten_tokens: number | null;
    changed_blocks: string[];
    fallback_reason: string | null;
  };
  pipeline_trace?: PipelineTrace;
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
  summary_l2?: string;
  protected: boolean;
}

export interface SegmentStatus {
  source: "store" | "compact_fallback" | string;
  reason: "no_segment" | "stale_segment" | "store_error" | null | string;
  stale: boolean;
}

export interface SegmentEntry {
  segment_id: string;
  label: string;
  position: number;
  atom_ids: string[];
  tokens: number;
  summary_l1: string;
  protected: boolean;
  generated_at: number;
  provider: string;
  model: string;
  manual_locked: boolean;
}

export interface SummaryStatusEntry {
  atom_id: string;
  content_hash: string;
  model_key: string;
  status: "missing" | "queued" | "running" | "ready" | "error" | "unavailable" | string;
  source: "cache" | "eager" | "on_demand" | "config" | string;
  updated_at: number;
  summary_text?: string | null;
  error?: string | null;
}

export interface CacheFrontierEntry {
  provider: string;
  frontier_position: number | null;
  cached_tokens: number;
  confidence: "high" | "medium" | "low" | "unknown" | string;
  reason: string;
}

export interface CacheRiskEntry {
  risk: "safe" | "breaking" | "unknown" | string;
  confidence: "high" | "medium" | "low" | "unknown" | string;
  invalidated_cached_tokens: number;
  estimated_extra_cost_usd: number | null;
  reason: string;
}

export interface AtomsResponse {
  turn_id: string;
  request_id: string;
  session_id: string;
  format: string;
  model: string;
  view_mode: "compact" | "segment";
  atoms: AtomEntry[];
  segments: SegmentEntry[];
  segment_status: SegmentStatus;
  compact_groups: CompactGroupEntry[];
  totals: {
    atom_count: number;
    segment_count: number;
    group_count: number;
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
  view_mode: "compact" | "segment";
  atoms: AtomEntry[];
  segments: SegmentEntry[];
  segment_status: SegmentStatus;
  compact_groups: CompactGroupEntry[];
  totals: {
    atom_count: number;
    segment_count: number;
    group_count: number;
    total_tokens: number;
  };
}

export type LevelName = "L0_METADATA" | "L1_PREVIEW" | "L2_SUMMARY" | "L3_FULL" | "L4_STUB";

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
  view_mode: "compact" | "segment";
  atoms: AtomEntry[];
  segments: SegmentEntry[];
  segment_status: SegmentStatus;
  summary_statuses: Record<string, SummaryStatusEntry>;
  compact_groups: CompactGroupEntry[];
  raw_request: Record<string, unknown> | null;
  cache_frontier: CacheFrontierEntry;
  cache_risks: Record<string, CacheRiskEntry>;
  preview: {
    total_original_tokens: number;
    total_rewritten_tokens: number;
    estimated_tokens_saved: number;
    changed_atoms: string[];
    per_atom_diff: ProposalDiffEntry[];
  } | null;
}

export interface PendingPreviewResponse {
  request_id: string;
  original_tokens: number;
  rewritten_tokens: number;
  estimated_tokens_saved: number;
  changed_atoms: string[];
  per_atom_diff: ProposalDiffEntry[];
  content_diffs: ContentDiffEntry[];
  rewritten_request: Record<string, unknown>;
}

export interface ContentDiffEntry {
  atom_id: string;
  level: LevelName;
  changed: boolean;
  original_text: string;
  rewritten_text: string;
  original_truncated: boolean;
  rewritten_truncated: boolean;
}

export interface ReleaseResponse {
  status: "released";
  request_id: string;
  recipe_id: string;
  action?: string;
}

export interface TuiOverviewDto {
  proxy: { status: string; listen: string; upstream: string };
  counters: {
    active_sessions: number;
    requests_per_minute: number;
    pending_hitl: number;
    errors_5m: number;
  };
  summary_workers: { enabled: boolean; queued: number; running: number; budget_state: string };
}

export interface TuiContextCacheDto {
  window: {
    used_tokens: number;
    context_window: number;
    usage_ratio: number;
    growth_tokens_per_minute: number;
  };
  cache: {
    read_ratio: number;
    frontier_position: number | null;
    risk: "safe" | "breaking" | "cache_risk_unknown" | string;
    confidence: "high" | "medium" | "low" | "unknown" | string;
  };
  mix: Record<string, number>;
  outside: { omitted_recoverable_tokens: number; staged_plan_count: number };
  selected_session_id?: string | null;
  selected_request_id?: string | null;
}

export interface TuiRequestListDto {
  requests: Array<{
    request_id: string;
    session_id: string;
    conversation_id: string | null;
    client: string;
    state: string;
    model: string;
    tokens: number;
    cache_read_ratio: number;
    plan_state: string;
    summary: string;
    selected: boolean;
  }>;
  selected_request_id: string | null;
}

export interface TuiHitlReviewDto {
  request_id: string;
  plan_id: string;
  mode: string;
  budget: { payload_tokens: number; context_window: number; saved_tokens: number };
  cache: {
    risk: string;
    invalidated_cached_tokens: number;
    estimated_extra_cost_usd: number | null;
  };
  blocks: Array<{
    block_id: string;
    depth: string;
    kind: string;
    tokens: number;
    cache_risk: string;
    status: string;
    title: string;
    gist: string;
  }>;
  actions: { can_apply: boolean; can_stage: boolean; can_fallback_transparent: boolean };
}

export interface TuiBlockDetailDto {
  block_id: string;
  kind: string;
  selected_depth: string;
  title: string;
  gist: string;
  source_refs: string[];
  token_cost_by_depth: Record<string, number>;
  summary_status: string;
  provenance: Record<string, unknown>;
  rationale: string;
  raw_state: string;
}

export interface TuiActionPreviewDto {
  request_id: string;
  action: string;
  target_block_id: string;
  from_depth: string;
  to_depth: string;
  preview: {
    status: "ok" | "rejected" | string;
    code: string | null;
    requested_depth: string;
    effective_depth: string;
    tokens_before: number;
    tokens_after: number;
    estimated_tokens_saved: number;
    cache_risk: string;
    invalidated_cached_tokens: number;
    warnings: string[];
  };
}
