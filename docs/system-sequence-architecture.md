# ctxpress System Sequence And Architecture

> Created: 2026-05-25
>
> Scope: current TUI-oriented ctxpress runtime. Web UI is intentionally not
> expanded here.

## 1. One-Screen Mental Model

ctxpress sits between the client and the upstream model provider. It observes
the raw request, keeps memory up to date, optionally assembles a denser context,
and exposes the whole process through TUI inspector and HITL surfaces.

```mermaid
flowchart LR
  Client["OpenCode / SDK Client"] --> Proxy["ctxpress Proxy<br/>transport + format detection"]
  Proxy --> Analyzer["Payload Analyzer<br/>atoms, token estimate, source refs"]
  Proxy --> Store["Store<br/>MemoryStore + SQLite"]
  Proxy --> Policy{"Mode Decision"}

  Policy -->|transparent or below threshold| ForwardRaw["Forward Original Payload"]
  Policy -->|auto| Auto["Auto Context Assembly"]
  Policy -->|HITL hold| HitlCoord["HITL Coordinator<br/>pending review"]

  Store --> MemoryBuild["MemoryEvent Builder<br/>turns, facts, summaries, anchors"]
  MemoryBuild --> Store

  Auto --> Catchup["Memory Index Catch-up"]
  Catchup --> Compression["Compression Path<br/>closed MemoryEvent summaries"]
  Catchup --> Retrieval["Add-Memory Retrieval<br/>similarity + filters"]
  Retrieval --> Projection["Card Projection<br/>facts, turns, tools, sources"]
  Compression --> Compiler["Context Compiler<br/>logical plan to physical payload"]
  Projection --> Planner["Greedy Planner<br/>selected cards + depths"]
  Planner --> Compiler

  HitlCoord --> HitlApi["TUI HITL APIs"]
  HitlApi --> EventBrowse["MemoryEvent Browser"]
  EventBrowse --> Projection
  Projection --> HumanDraft["Human Draft<br/>selected cards + depths"]
  HumanDraft --> Compiler

  Compiler --> Materializer["Materializer<br/>replacement or manifest"]
  Materializer --> Forwarded["Provider-valid Payload"]
  ForwardRaw --> Upstream["Upstream LLM Provider"]
  Forwarded --> Upstream
  Upstream --> Proxy
  Proxy --> Client

  Store --> TuiApi["TUI APIs<br/>snapshot, inspector, hitl context"]
  TuiApi --> Tui["TUI<br/>overview, inspector, HITL"]
```

## 2. Runtime Architecture

The system has four practical layers:

```text
Transport
  Receives client requests and forwards provider-compatible payloads.

Observation
  Records raw request/response facts, atoms, source refs, token estimates,
  cache hints, and request lifecycle events.

Memory And Assembly
  Builds MemoryEvents, retrieves relevant cards, compresses visible history,
  and compiles a logical context plan into a physical payload.

TUI Surfaces
  Read-only inspector for traces and manual HITL editor for human card
  selection.
```

```mermaid
flowchart TB
  subgraph Transport["Transport Layer"]
    Proxy["proxy/server.py<br/>FastAPI proxy"]
    ProviderFmt["Provider Format Adapters<br/>OpenAI compatible / Anthropic style"]
    Upstream["Upstream Provider"]
  end

  subgraph Observation["Observation Layer"]
    EventBus["EventBus<br/>RequestStart / RequestEnd"]
    Analyzer["PayloadAnalysis<br/>tokens + composition"]
    Inspector["Inspector DTOs<br/>wire, payload, pipeline, diff"]
  end

  subgraph StoreLayer["Store Layer"]
    HotStore["MemoryStore<br/>hot in-memory index"]
    Sqlite["SQLite Store<br/>raw payloads, turns, events, artifacts"]
    WAL["WriteAheadStore<br/>hot path + disk persistence"]
  end

  subgraph Memory["Memory Layer"]
    Canonical["CanonicalTurn<br/>completed request turn"]
    HistorySync["Visible History Sync<br/>closed history turns"]
    Builder["MemoryEventBuilder<br/>segmentation + summaries + facts"]
    Embeddings["Embedding Provider"]
    MemoryLLM["Memory LLM<br/>boundary, summary, facts"]
  end

  subgraph Assembly["Assembly Layer"]
    Retrieval["MemoryRetrievalService<br/>event retrieval + turn rerank"]
    Projection["CardProjectionService<br/>ProjectedCard inventory"]
    Compression["Compression Planner<br/>closed event summaries"]
    Greedy["GreedyAssemblyPlanner<br/>budgeted card selection"]
    HitlAdapter["HITL Adapter<br/>manual draft to AssemblyPlan"]
    Compiler["Context Compiler"]
    Materializer["Materializer<br/>replacement / manifest"]
  end

  subgraph TUI["TUI Layer"]
    Snapshot["TuiClient Snapshot<br/>requests + inspector + hitl"]
    Overview["1 Overview"]
    Pipeline["2 Inspector Pipeline / Diff"]
    Hitl["3 HITL<br/>MemoryEvent browser + card draft"]
  end

  Proxy --> ProviderFmt --> Upstream
  Proxy --> EventBus
  Proxy --> Analyzer
  EventBus --> WAL
  WAL --> HotStore
  WAL --> Sqlite

  EventBus --> Builder
  Analyzer --> Inspector
  HistorySync --> Canonical
  Canonical --> Builder
  Builder --> Embeddings
  Builder --> MemoryLLM
  Builder --> HotStore
  Builder --> Sqlite

  HotStore --> Retrieval
  HotStore --> Compression
  Retrieval --> Projection
  Projection --> Greedy
  Compression --> Compiler
  Greedy --> Compiler
  HitlAdapter --> Compiler
  Compiler --> Materializer
  Materializer --> Proxy

  Sqlite --> Snapshot
  HotStore --> Snapshot
  Inspector --> Snapshot
  Snapshot --> Overview
  Snapshot --> Pipeline
  Snapshot --> Hitl
```

## 3. Core Data Objects

```mermaid
flowchart LR
  Raw["Raw Provider Payload"] --> Atom["Atom<br/>source path + token estimate"]
  Raw --> CanonicalTurn["CanonicalTurn<br/>user + assistant + tools"]

  CanonicalTurn --> MemoryEvent["MemoryEvent<br/>dynamic topic interval"]
  MemoryEvent --> Summary["EventSummary"]
  MemoryEvent --> Anchor["BoundaryAnchor"]
  MemoryEvent --> Facts["FactRecord"]
  MemoryEvent --> RawRef["RawEventContextRef<br/>recoverable full turns"]

  Summary --> Cards["Projected Cards"]
  Facts --> Cards
  RawRef --> Cards
  Anchor --> RetrievalIndex["Retrieval Index"]

  Cards --> CandidateSet["CandidateSet"]
  CandidateSet --> AssemblyPlan["AssemblyPlan<br/>logical layer"]
  AssemblyPlan --> MaterializedPayload["MaterializedPayload<br/>physical provider payload"]

  Cards --> HitlDraft["HITL Logical Draft<br/>human selected cards"]
  HitlDraft --> AssemblyPlan
```

Key distinction:

```text
MemoryEvent and cards are logical memory/context objects.
MaterializedPayload is the physical payload sent to the provider.
Auto and HITL should share the same objects before compilation.
```

## 4. Auto Request Sequence

This is the normal request path when ctxpress is not held by HITL.

```mermaid
sequenceDiagram
  autonumber
  participant Client as Client
  participant Proxy as ctxpress Proxy
  participant Store as Store
  participant Scheduler as Memory Scheduler
  participant Retrieval as Retrieval Service
  participant Assembly as Context Assembly
  participant Materializer as Materializer
  participant Upstream as Upstream Provider
  participant TUI as TUI Inspector

  Client->>Proxy: POST chat/completions style request
  Proxy->>Proxy: detect provider format and analyze payload
  Proxy->>Store: write RequestStart and raw request
  Proxy->>Store: sync visible closed history turns
  Proxy->>Scheduler: schedule memory build if new history turns exist

  alt context assembly not needed
    Proxy->>Upstream: forward original payload
  else auto assembly needed
    Proxy->>Scheduler: wait for memory index catch-up within timeout
    Proxy->>Assembly: build compression plan for visible closed events
    Proxy->>Retrieval: retrieve relevant MemoryEvents for current user query
    Retrieval->>Store: read summaries, anchors, raw refs, facts
    Retrieval-->>Assembly: CandidateSet
    Assembly->>Assembly: apply score threshold and coverage guard
    Assembly->>Assembly: greedy select cards under budget
    Assembly->>Materializer: compile plan plus raw payload
    Materializer-->>Proxy: provider-valid materialized payload
    Proxy->>Upstream: forward materialized payload
  end

  Upstream-->>Proxy: model response
  Proxy->>Store: write RequestEnd and response text
  Proxy->>Scheduler: RequestEnd triggers MemoryEvent build
  Proxy-->>Client: response stream or JSON
  TUI->>Store: read request, inspector, pipeline, diff
```

## 5. MemoryEvent Build Sequence

Memory construction happens after completed requests and after visible history
sync writes new historical turns.

```mermaid
sequenceDiagram
  autonumber
  participant EventBus as EventBus
  participant Scheduler as MemoryEventScheduler
  participant Builder as MemoryEventBuilder
  participant Store as Store
  participant Embed as Embedding Provider
  participant LLM as Memory LLM
  participant TUI as TUI Pipeline

  EventBus->>Scheduler: RequestEnd
  Scheduler->>Builder: process session
  Builder->>Store: list canonical turns
  Builder->>Embed: embed turn topic signals
  Builder->>Builder: compute MI boundary score and keyword boundary score
  Builder->>LLM: optional boundary decision
  Builder->>Store: write or update MemoryEvents

  loop each active MemoryEvent
    Builder->>LLM: summarize event for retrieval
    Builder->>Store: write EventSummary and embedding record
    Builder->>Store: write RawEventContextRef
    alt event closed
      Builder->>LLM: consolidate facts
      Builder->>Store: write refined facts
      Builder->>LLM: write boundary anchor
      Builder->>Store: write BoundaryAnchor
    else event open
      Builder->>Store: keep turn-level facts attached to source turn
    end
  end

  TUI->>Store: render MemoryEvent pipeline state
```

## 6. HITL Manual Assembly Sequence

HITL and auto use the same memory/card/compiler objects. The difference is that
HITL lets the user choose cards manually.

```mermaid
sequenceDiagram
  autonumber
  participant Client as Client
  participant Proxy as ctxpress Proxy
  participant Coord as HITL Coordinator
  participant TUI as TUI HITL
  participant API as TUI HITL API
  participant Store as Store
  participant Projection as Card Projection
  participant Compiler as Context Compiler
  participant Materializer as Materializer
  participant Upstream as Upstream Provider

  Client->>Proxy: send request
  Proxy->>Coord: hold request for HITL review
  TUI->>API: fetch pending review and hitl-context
  API->>Store: sync visible history and check ready MemoryEvents
  API-->>TUI: MemoryEvent browser state

  alt no ready MemoryEvents yet
    TUI->>TUI: show indexing or legacy fallback
  else ready MemoryEvents exist
    TUI->>API: load selected MemoryEvent cards
    API->>Projection: project event turns, facts, tools, sources
    Projection->>Store: read raw refs, summaries, facts
    API-->>TUI: card collections
    TUI->>TUI: user selects cards and depths
  end

  TUI->>API: compile logical draft
  API->>Compiler: selected cards plus constraints
  Compiler->>Materializer: logical draft to physical payload
  Materializer-->>API: compile result and preview payload
  API-->>TUI: token estimate, timeline, warnings, preview

  TUI->>API: release HITL draft
  API->>Coord: resolve held request with materialized payload
  Coord->>Proxy: continue held request
  Proxy->>Upstream: forward physical payload
  Upstream-->>Proxy: model response
  Proxy-->>Client: response
```

## 7. TUI Inspector Sequence

The TUI is a read/write control surface. It does not own the memory model or
compile provider payloads.

```mermaid
sequenceDiagram
  autonumber
  participant User as User
  participant TUI as Rich TUI
  participant API as TUI APIs
  participant Store as Store
  participant Compiler as Context Compiler

  User->>TUI: open screen 1, 2, or 3
  TUI->>API: fetch snapshot
  API->>Store: read requests, turns, inspector DTOs
  API-->>TUI: overview and selected request state

  alt screen 2 inspector
    TUI->>API: fetch payload, diff, pipeline tree
    API->>Store: read raw payload, MaterializedPayload, MemoryEvents
    API-->>TUI: explain original vs forwarded and pipeline assets
  else screen 3 HITL
    TUI->>API: fetch HITL review and hitl-context
    API->>Compiler: compile current draft when requested
    API-->>TUI: MemoryEvents, cards, draft, compile preview
  end

  User->>TUI: navigate with j/k, expand, load cards, select depths
  TUI->>API: apply draft or release when requested
```

## 8. Current Boundaries And Invariants

```text
1. Transport owns forwarding and HITL hold/resume.
2. Store owns raw facts and derived memory artifacts.
3. MemoryEvent builder owns segmentation, summaries, anchors, and refined facts.
4. Retrieval owns relevance.
5. Assembly owns selection, depth, budget, and rationale.
6. Materializer owns provider-valid physical payload creation.
7. TUI owns navigation, display, and user draft edits only.
8. Auto and HITL should share MemoryEvent -> cards -> logical draft -> compiler.
9. Debug traces belong in logs and inspector; primary HITL UI should show usable context.
10. Already closed MemoryEvents should be stable; future events should not mutate them.
```

## 9. Practical Reading Order In The TUI

```text
1 Overview
  Is ctxpress observing requests? Is HITL armed? Are recent turns completed?

2 Inspector Pipeline
  What did memory build? Which MemoryEvents, turns, summaries, facts, and raw refs exist?

2 Inspector Diff
  Did ctxpress change the provider payload? What changed between original and forwarded?

3 HITL
  Which MemoryEvents are available? Which cards did I select? What will the compiler send?
```

