import { create } from "zustand";
import {
  fetchPendingDetail,
  releasePending,
  useAutoPending,
} from "../api/hitl";
import type { LevelName, PendingDetailResponse } from "../api/types";

interface PendingStore {
  detail: PendingDetailResponse | null;
  loading: boolean;
  error: string | null;
  editedLevels: Record<string, LevelName> | null;
  expandedGroups: Set<string>;
  releasing: boolean;
  released: boolean;

  loadDetail: (requestId: string) => void;
  setAtomLevel: (atomId: string, level: LevelName) => void;
  setGroupLevel: (atomIds: string[], level: LevelName) => void;
  toggleGroup: (groupId: string) => void;
  release: (requestId: string) => void;
  useAuto: (requestId: string) => void;
  reset: () => void;
}

let _detailSeq = 0;

export const usePendingStore = create<PendingStore>((set, get) => ({
  detail: null,
  loading: false,
  error: null,
  editedLevels: null,
  expandedGroups: new Set(),
  releasing: false,
  released: false,

  loadDetail: (requestId) => {
    const seq = ++_detailSeq;
    set({ loading: true, error: null, released: false });
    fetchPendingDetail(requestId)
      .then((data) => {
        if (seq !== _detailSeq) return;
        set({
          detail: data,
          editedLevels: { ...data.proposed_recipe.block_levels },
          loading: false,
        });
      })
      .catch((e) => {
        if (seq !== _detailSeq) return;
        set({ loading: false, error: e.message });
      });
  },

  setAtomLevel: (atomId, level) => {
    const { editedLevels } = get();
    if (!editedLevels) return;
    set({ editedLevels: { ...editedLevels, [atomId]: level } });
  },

  setGroupLevel: (atomIds, level) => {
    const { detail, editedLevels } = get();
    if (!editedLevels || !detail) return;
    const atomMap = new Map(detail.atoms.map((a) => [a.atom_id, a]));
    const next = { ...editedLevels };
    for (const aid of atomIds) {
      const atom = atomMap.get(aid);
      if (atom && !atom.protected) {
        next[aid] = level;
      }
    }
    set({ editedLevels: next });
  },

  toggleGroup: (groupId) => {
    const { expandedGroups } = get();
    const next = new Set(expandedGroups);
    if (next.has(groupId)) next.delete(groupId);
    else next.add(groupId);
    set({ expandedGroups: next });
  },

  release: (requestId) => {
    const { editedLevels } = get();
    if (!editedLevels) return;
    set({ releasing: true, error: null });
    releasePending(requestId, editedLevels)
      .then(() => {
        set({ releasing: false, released: true });
      })
      .catch((e) => {
        set({ releasing: false, error: e.message });
      });
  },

  useAuto: (requestId) => {
    set({ releasing: true, error: null });
    useAutoPending(requestId)
      .then(() => {
        set({ releasing: false, released: true });
      })
      .catch((e) => {
        set({ releasing: false, error: e.message });
      });
  },

  reset: () => {
    _detailSeq++;
    set({
      detail: null,
      loading: false,
      error: null,
      editedLevels: null,
      expandedGroups: new Set(),
      releasing: false,
      released: false,
    });
  },
}));
