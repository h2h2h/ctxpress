# Duplicate Request And Memory Turn Observation

Created: 2026-05-24

## Background

While checking auto assembly request `7fbe2f421e74`, ctxpress selected memory from
an older turn whose user text was also:

```text
有哪些常见粤菜
```

At first this looked like an add-memory novelty problem. After tracing the
SQLite records and logs, the more upstream issue is that the same raw provider
payload appeared multiple times in the same session and was recorded as multiple
canonical turns.

## Observed Timeline

Session:

```text
sess:f8cba433e2bb005e
```

Relevant turns:

```text
19:14:04  9db4151474f5   有哪些常见粤菜   HITL hold, not forwarded, assistant empty
19:15:06  d3359ab96416   有哪些常见粤菜   forwarded, assistant response recorded
19:51:51  d495dd5c7c2f   有哪些常见粤菜   forwarded again, assistant response recorded
20:40:20  7fbe2f421e74   客家菜属于粤菜吗
```

For the first three request ids, `raw_request_json` was identical:

```text
sha256: 7877adf076aa95776c8990fc4a02d29cf3187a9ba37856836667c7dfa0d8d9b8
length: 69545
```

The logged request body size was also identical:

```text
body_bytes: 73099
```

## Immediate Effect

The memory timeline ended up containing several canonical turns with the same
current user text and the same original request payload.

Later, when request `7fbe2f421e74` asked:

```text
客家菜属于粤菜吗
```

retrieval selected cards from `d3359ab96416`, an older completed turn about:

```text
有哪些常见粤菜
```

The new context coverage filter correctly rejected cards whose backing turns
were already visible in the current raw context. However, `d3359ab96416` was not
currently visible, so it passed the coverage check even though it was
semantically close to another visible repeated turn.

## Likely Causes

There are two plausible causes, and they may both apply.

### 1. Client Retry Or Manual Resend

The opencode client may have had a request interrupted, failed, timed out, or
felt stuck. The user may then have used `/undo` and resent the same message.

From ctxpress's perspective, this appears as a new HTTP request with a new
request id, even when the raw request payload is byte-identical to a previous
one.

### 2. HITL Lifecycle Mismatch

Current HITL mode is not fully aligned with the memory lifecycle.

Today, a canonical turn can be created at request start. If the request enters
HITL hold and is not forwarded, ctxpress can still leave behind a canonical turn
whose assistant text is empty.

This creates a pending or incomplete turn in the timeline. Even if it does not
become a ready MemoryEvent, it can make turn indexes and inspector output harder
to reason about.

## Current Code Behavior

The current persistence flow effectively does this:

```text
RequestStart
-> create canonical turn using the current request_id

RequestEnd
-> attach assistant response to that same turn
```

This means repeated identical raw payloads become separate canonical turns,
because each HTTP request gets a fresh request id.

History sync already has some semantic matching for visible historical turns,
but current request ingestion does not yet have an idempotency guard for
duplicate raw provider payloads.

## Why Context Coverage Alone Is Not Enough

Context coverage answers:

```text
Is this exact backing turn/source already visible in the current payload?
```

It does not answer:

```text
Is this card semantically duplicate with a different visible turn?
Was this older turn created by a retry or resend of the same raw request?
```

Therefore, coverage filtering fixed exact visible-turn duplication, but cannot
fully solve retry-created duplicate turns.

## Possible Fix Directions

1. Delay canonical turn finalization until the request has actually produced a
   response.
2. Do not let HITL hold, cancel, timeout, or non-forwarded requests become
   normal memory turns.
3. Add request-level idempotency detection for repeated raw payloads within the
   same session.
4. Mark detected duplicates with metadata such as `duplicate_of` and exclude
   them from MemoryEvent construction and retrieval by default.
5. Keep RFC-0011 novelty guard as an additional downstream protection, but do
   not rely on novelty to compensate for retry duplication.

## Working Principle

```text
Clients may retry, but memory should not treat every retry as a new experience.
```
