import { create } from "zustand";
import {
  fetchPendingDetail,
  releasePending,
  useAutoPending,
} from "../api/hitl";
import type { LevelName, PendingDetailResponse } from "../api/types";

type LevelMap = Record<string, LevelName>;

interface EditorSnapshot {
  levels: LevelMap;
  pinnedAtoms: string[];
}

interface PendingStore {
  detail: PendingDetailResponse | null;
  loading: boolean;
  error: string | null;
  editedLevels: LevelMap | null;
  pinnedAtoms: Set<string>;
  undoStack: EditorSnapshot[];
  redoStack: EditorSnapshot[];
  expandedGroups: Set<string>;
  releasing: boolean;
  released: boolean;

  loadDetail: (requestId: string) => void;
  setAtomLevel: (atomId: string, level: LevelName) => void;
  setGroupLevel: (atomIds: string[], level: LevelName) => void;
  togglePin: (atomId: string) => void;
  undo: () => void;
  redo: () => void;
  resetToProposed: () => void;
  restoreDraft: (levels: LevelMap, pinnedAtoms?: string[]) => void;
  toggleGroup: (groupId: string) => void;
  release: (requestId: string) => void;
  useAuto: (requestId: string) => void;
  reset: () => void;
}

let _detailSeq = 0;

function cloneLevels(levels: LevelMap): LevelMap {
  return { ...levels };
}

function snapshot(levels: LevelMap, pinnedAtoms: Set<string>): EditorSnapshot {
  return { levels: cloneLevels(levels), pinnedAtoms: [...pinnedAtoms] };
}

function sameLevels(a: LevelMap, b: LevelMap): boolean {
  const aKeys = Object.keys(a);
  const bKeys = Object.keys(b);
  if (aKeys.length !== bKeys.length) return false;
  return aKeys.every((key) => a[key] === b[key]);
}

function samePins(a: Set<string>, b: Set<string>): boolean {
  if (a.size !== b.size) return false;
  for (const item of a) {
    if (!b.has(item)) return false;
  }
  return true;
}

export const usePendingStore = create<PendingStore>((set, get) => ({
  detail: null,
  loading: false,
  error: null,
  editedLevels: null,
  pinnedAtoms: new Set(),
  undoStack: [],
  redoStack: [],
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
          pinnedAtoms: new Set(),
          undoStack: [],
          redoStack: [],
          loading: false,
        });
      })
      .catch((e) => {
        if (seq !== _detailSeq) return;
        set({ loading: false, error: e.message });
      });
  },

  setAtomLevel: (atomId, level) => {
    const { editedLevels, pinnedAtoms, undoStack } = get();
    if (!editedLevels) return;
    if (pinnedAtoms.has(atomId)) return;
    const next = { ...editedLevels, [atomId]: level };
    if (sameLevels(editedLevels, next)) return;
    set({
      editedLevels: next,
      undoStack: [...undoStack, snapshot(editedLevels, pinnedAtoms)],
      redoStack: [],
    });
  },

  setGroupLevel: (atomIds, level) => {
    const { detail, editedLevels, pinnedAtoms, undoStack } = get();
    if (!editedLevels || !detail) return;
    const atomMap = new Map(detail.atoms.map((a) => [a.atom_id, a]));
    const next = { ...editedLevels };
    for (const aid of atomIds) {
      const atom = atomMap.get(aid);
      if (atom && !atom.protected && !pinnedAtoms.has(aid)) {
        next[aid] = level;
      }
    }
    if (sameLevels(editedLevels, next)) return;
    set({
      editedLevels: next,
      undoStack: [...undoStack, snapshot(editedLevels, pinnedAtoms)],
      redoStack: [],
    });
  },

  togglePin: (atomId) => {
    const { editedLevels, pinnedAtoms, undoStack } = get();
    if (!editedLevels) return;
    const nextPins = new Set(pinnedAtoms);
    const nextLevels = { ...editedLevels };
    if (nextPins.has(atomId)) {
      nextPins.delete(atomId);
    } else {
      nextPins.add(atomId);
      nextLevels[atomId] = "L3_FULL";
    }
    if (sameLevels(editedLevels, nextLevels) && samePins(pinnedAtoms, nextPins)) return;
    set({
      editedLevels: nextLevels,
      pinnedAtoms: nextPins,
      undoStack: [...undoStack, snapshot(editedLevels, pinnedAtoms)],
      redoStack: [],
    });
  },

  undo: () => {
    const { editedLevels, pinnedAtoms, undoStack, redoStack } = get();
    if (!editedLevels || undoStack.length === 0) return;
    const previous = undoStack[undoStack.length - 1];
    if (!previous) return;
    set({
      editedLevels: cloneLevels(previous.levels),
      pinnedAtoms: new Set(previous.pinnedAtoms),
      undoStack: undoStack.slice(0, -1),
      redoStack: [...redoStack, snapshot(editedLevels, pinnedAtoms)],
    });
  },

  redo: () => {
    const { editedLevels, pinnedAtoms, undoStack, redoStack } = get();
    if (!editedLevels || redoStack.length === 0) return;
    const next = redoStack[redoStack.length - 1];
    if (!next) return;
    set({
      editedLevels: cloneLevels(next.levels),
      pinnedAtoms: new Set(next.pinnedAtoms),
      undoStack: [...undoStack, snapshot(editedLevels, pinnedAtoms)],
      redoStack: redoStack.slice(0, -1),
    });
  },

  resetToProposed: () => {
    const { detail, editedLevels, pinnedAtoms, undoStack } = get();
    if (!detail || !editedLevels) return;
    const nextLevels = { ...detail.proposed_recipe.block_levels };
    const nextPins = new Set<string>();
    if (sameLevels(editedLevels, nextLevels) && samePins(pinnedAtoms, nextPins)) return;
    set({
      editedLevels: nextLevels,
      pinnedAtoms: nextPins,
      undoStack: [...undoStack, snapshot(editedLevels, pinnedAtoms)],
      redoStack: [],
    });
  },

  restoreDraft: (levels, draftPins = []) => {
    const { detail } = get();
    if (!detail) return;
    const known = new Set(detail.atoms.map((atom) => atom.atom_id));
    const nextLevels = { ...detail.proposed_recipe.block_levels };
    for (const [atomId, level] of Object.entries(levels)) {
      if (known.has(atomId)) nextLevels[atomId] = level;
    }
    const nextPins = new Set(draftPins.filter((atomId) => known.has(atomId)));
    for (const atomId of nextPins) {
      nextLevels[atomId] = "L3_FULL";
    }
    set({
      editedLevels: nextLevels,
      pinnedAtoms: nextPins,
      undoStack: [],
      redoStack: [],
    });
  },

  toggleGroup: (groupId) => {
    const { expandedGroups } = get();
    const next = new Set(expandedGroups);
    if (next.has(groupId)) next.delete(groupId);
    else next.add(groupId);
    set({ expandedGroups: next });
  },

  release: (requestId) => {
    const { editedLevels, pinnedAtoms } = get();
    if (!editedLevels) return;
    set({ releasing: true, error: null });
    releasePending(requestId, editedLevels, [...pinnedAtoms])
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
      pinnedAtoms: new Set(),
      undoStack: [],
      redoStack: [],
      expandedGroups: new Set(),
      releasing: false,
      released: false,
    });
  },
}));
