import type {
  PendingDetailResponse,
  PendingEntry,
  PendingPreviewResponse,
  ReleaseResponse,
} from "./types";

export async function fetchPendingList(): Promise<{ pending: PendingEntry[] }> {
  const res = await fetch("/_api/hitl/pending");
  if (!res.ok) throw new Error(`fetch pending list: ${res.status}`);
  return res.json() as Promise<{ pending: PendingEntry[] }>;
}

export async function fetchPendingDetail(
  requestId: string,
): Promise<PendingDetailResponse> {
  const res = await fetch(
    `/_api/hitl/pending/${encodeURIComponent(requestId)}`,
  );
  if (!res.ok) throw new Error(`fetch pending detail: ${res.status}`);
  return res.json() as Promise<PendingDetailResponse>;
}

export async function previewPending(
  requestId: string,
  blockLevels: Record<string, string>,
  pinnedAtoms: string[] = [],
  operations: unknown[] = [],
): Promise<PendingPreviewResponse> {
  const res = await fetch(
    `/_api/hitl/${encodeURIComponent(requestId)}/preview`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        block_levels: blockLevels,
        pinned_atoms: pinnedAtoms,
        operations,
      }),
    },
  );
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    if (body?.code === "missing_summary") {
      throw new Error("L2 summary not ready");
    }
    throw new Error(
      body?.error || `preview pending recipe: ${res.status}`,
    );
  }
  return res.json() as Promise<PendingPreviewResponse>;
}

export async function releasePending(
  requestId: string,
  blockLevels: Record<string, string>,
  pinnedAtoms: string[] = [],
  operations: unknown[] = [],
): Promise<ReleaseResponse> {
  const res = await fetch(
    `/_api/hitl/${encodeURIComponent(requestId)}/release`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        block_levels: blockLevels,
        pinned_atoms: pinnedAtoms,
        operations,
      }),
    },
  );
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    throw new Error(
      body?.error || `release pending: ${res.status}`,
    );
  }
  return res.json() as Promise<ReleaseResponse>;
}

export async function useAutoPending(
  requestId: string,
): Promise<ReleaseResponse> {
  const res = await fetch(
    `/_api/hitl/${encodeURIComponent(requestId)}/use-auto`,
    { method: "POST" },
  );
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    throw new Error(
      body?.error || `use-auto pending: ${res.status}`,
    );
  }
  return res.json() as Promise<ReleaseResponse>;
}
