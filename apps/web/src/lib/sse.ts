import type { TraceEvent } from "./api";

export async function subscribe(
  run: string, token: string, signal: AbortSignal, onEvent: (event: TraceEvent) => void, onError: (error: string) => void,
) {
  let cursor = 0;
  let delay = 400;
  while (!signal.aborted) {
    try {
      const response = await fetch(`/api/runs/${run}/events`, {
        headers: { Authorization: `Bearer ${token}`, "Last-Event-ID": String(cursor), Accept: "text/event-stream" },
        cache: "no-store", signal,
      });
      if ([401, 403, 404].includes(response.status)) {
        onError(`无法订阅此任务（${response.status}）`);
        return;
      }
      if (!response.ok || !response.body) throw new Error("事件连接暂不可用");
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      try {
        while (!signal.aborted) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const records = buffer.split(/\r?\n\r?\n/);
          buffer = records.pop() || "";
          for (const record of records) {
            const data = record.split(/\r?\n/).filter((line) => line.startsWith("data:")).map((line) => line.slice(5)).join("\n");
            if (!data) continue;
            const event = JSON.parse(data) as TraceEvent;
            if (event.seq <= cursor) continue;
            cursor = event.seq;
            delay = 400;
            onEvent(event);
          }
        }
      } finally {
        reader.releaseLock();
      }
    } catch {
      if (signal.aborted) return;
    }
    await new Promise((resolve) => setTimeout(resolve, delay));
    delay = Math.min(delay * 2, 6000);
  }
}
