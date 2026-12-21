"use client";

import { AssistantRuntimeProvider, MessagePrimitive, ThreadPrimitive, useExternalStoreRuntime } from "@assistant-ui/react";
import { ArrowUp, Layers3 } from "lucide-react";
import { useMemo, useState } from "react";
import type { TraceEvent } from "@/lib/api";

function UserMessage() {
  return <MessagePrimitive.Root className="bubble user"><MessagePrimitive.Parts /></MessagePrimitive.Root>;
}
function AssistantMessage() {
  return <MessagePrimitive.Root className="bubble assistant"><MessagePrimitive.Parts /></MessagePrimitive.Root>;
}

type ChatMessage = { id: string; role: "user" | "assistant"; content: { type: "text"; text: string }[] };
const convertMessage = (message: ChatMessage) => message;
const messageComponents = { UserMessage, AssistantMessage };
const onNew = async () => {};

export default function ChatThread({ query, events, disabled, busy, onSend }: {
  query?: string; events: TraceEvent[]; busy: boolean; disabled: boolean; onSend: (text: string) => Promise<void>;
}) {
  const [input, setInput] = useState("");
  const draft = events.filter((event) => event.type === "token.delta").map((event) => String(event.payload.text || "")).join("");
  const audit = events.findLast((event) => event.type === "run.completed" || event.type === "run.degraded" || event.type === "run.error");
  const final = audit ? (audit.type === "run.completed" ? "任务已结束，审计面板中可查看每条结论和证据。"
    : `任务需要处理。${audit.payload.reason || "请查看执行记录。"}`) : "";
  const messages = useMemo<ChatMessage[]>(() => {
    if (!query) return [];
    const result: ChatMessage[] = [{ id: "query", role: "user", content: [{ type: "text", text: query }] }];
    if (draft || final) result.push({ id: "answer", role: "assistant",
      content: [{ type: "text", text: final || `模型草稿 · 尚待验证\n${draft}` }] });
    return result;
  }, [query, draft, final]);
  const store = useMemo(() => ({ messages, isRunning: busy, convertMessage, onNew }), [messages, busy]);
  const runtime = useExternalStoreRuntime(store);
  return <AssistantRuntimeProvider runtime={runtime}>
    <ThreadPrimitive.Root className="thread">
      <ThreadPrimitive.Viewport className="thread-viewport">
        {!query && <div className="welcome"><div className="welcome-icon"><Layers3 size={27} /></div>
          <h2>从规范开始一次代码变更</h2>
          <p>先选择工作区并上传规范。描述要实现的条款，Agent 会检索证据并提交可审阅的变更。</p>
        </div>}
        <ThreadPrimitive.Messages components={messageComponents} />
      </ThreadPrimitive.Viewport>
      <form className="composer" onSubmit={(event) => {
        event.preventDefault();
        const text = input.trim();
        if (disabled || busy || !text) return;
        void onSend(text).then(() => setInput((current) => current === input ? "" : current));
      }}>
        <textarea aria-label="任务描述" placeholder="例如：按订单接口规范修正金额单位，并运行回归测试"
          rows={2} maxLength={2000} disabled={disabled} value={input} onChange={(event) => setInput(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              event.currentTarget.form?.requestSubmit();
            }
          }} />
        <button className="send" aria-label="发送任务" disabled={disabled || busy || !input.trim()}><ArrowUp size={18} /></button>
      </form>
    </ThreadPrimitive.Root>
  </AssistantRuntimeProvider>;
}
