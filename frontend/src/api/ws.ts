import type { WsMessage } from "./types";

type WsEventType =
  | "RequestStart"
  | "RequestEnd"
  | "request_start"
  | "request_end"
  | "session_seen"
  | "hello"
  | "heartbeat";

const REFRESH_EVENTS: Set<WsEventType> = new Set([
  "RequestStart",
  "RequestEnd",
  "request_start",
  "request_end",
  "session_seen",
]);

interface WsClientOptions {
  onEvent: (msg: WsMessage) => void;
  onOpen?: () => void;
}

export function createWsClient(opts: WsClientOptions): { close: () => void } {
  let ws: WebSocket | null = null;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let delay = 1000;
  let disposed = false;

  function getWsUrl(): string {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    return `${proto}//${location.host}/_ws/events`;
  }

  function connect(): void {
    if (disposed) return;
    ws = new WebSocket(getWsUrl());

    ws.onopen = () => {
      delay = 1000;
      opts.onOpen?.();
    };

    ws.onmessage = (e) => {
      try {
        const msg: WsMessage = JSON.parse(e.data);
        if (REFRESH_EVENTS.has(msg.type as WsEventType)) {
          opts.onEvent(msg);
        }
      } catch {
        // ignore malformed
      }
    };

    ws.onclose = () => {
      ws = null;
      if (!disposed) scheduleReconnect();
    };

    ws.onerror = () => {
      ws?.close();
    };
  }

  function scheduleReconnect(): void {
    if (disposed) return;
    timer = setTimeout(() => {
      delay = Math.min(delay * 2, 16_000);
      connect();
    }, delay);
  }

  connect();

  return {
    close() {
      disposed = true;
      if (timer) clearTimeout(timer);
      ws?.close();
      ws = null;
    },
  };
}
