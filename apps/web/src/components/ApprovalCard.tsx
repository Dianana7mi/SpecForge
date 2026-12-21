"use client";

import { FileDiff, ShieldCheck, Terminal, X } from "lucide-react";
import type { Ticket } from "@/lib/api";

export default function ApprovalCard({ ticket, busy, onDecide }: {
  ticket: Ticket; busy: boolean; onDecide: (id: string, decision: "approved" | "rejected") => Promise<void>;
}) {
  const exec = ticket.permission_scope === "sandbox_exec";
  const preview = ticket.payload_preview;
  return <article className={`approval ${exec ? "execution" : ""}`} data-testid={`approval-${ticket.permission_scope}`}>
    <header>{exec ? <Terminal size={16} /> : <FileDiff size={16} />}<strong>{exec ? "审批沙箱测试" : ticket.permission_scope === "file_write" ? "审批文件变更" : "审批 MCP 操作"}</strong>
      <code>{ticket.call_id}</code></header>
    {preview.path && <div className="artifact-path">{preview.path}</div>}
    <pre aria-label="待审批内容">{preview.diff || (preview.command ? preview.command.join(" ") : JSON.stringify(preview, null, 2))}</pre>
    <code title={ticket.param_digest} className="digest">参数 SHA-256 {ticket.param_digest}</code>
    <footer>
      <button disabled={busy} onClick={() => void onDecide(ticket.id, "rejected")}><X size={15} /> 拒绝</button>
      <button className="primary" disabled={busy} onClick={() => void onDecide(ticket.id, "approved")}><ShieldCheck size={15} /> 批准</button>
    </footer>
  </article>;
}
