"use client";

import { ExternalLink, FileCheck2, FileText } from "lucide-react";
import { useState } from "react";
import { openArtifact, type Audit } from "@/lib/api";
import { Badge, labels } from "./WorkspaceSidebar";

export default function EvidenceAuditDrawer({ audit, workspace, token, onRevision, onError }: {
  audit: Audit | null; workspace: string; token: string;
  onRevision: (id: string, status: string, note: string) => Promise<void>; onError: (error: string) => void;
}) {
  const [note, setNote] = useState("");
  const [status, setStatus] = useState("verified");
  const [logs, setLogs] = useState<Record<string, string>>({});
  if (!audit?.claims.length) return <div className="tab-body"><p className="muted">任务生成报告后，这里会关联规范证据与测试回执。</p></div>;
  return <div className="tab-body">
    <div className="audit-summary"><FileCheck2 size={17} /> {audit.all_verified ? "当前证据已核验" : "部分结论待核验"} <span>{audit.claims.length} 条断言</span></div>
    {audit.claims.map((claim) => <details key={claim.id} className="claim" data-testid="audit-claim">
      <summary><span>{claim.claim_text}</span><Badge status={claim.verify_status} /></summary>
      <section><h3><FileText size={14} /> 静态规范</h3>
        {claim.static.map((item) => <div key={item.id} className="evidence">
          <button onClick={() => void openArtifact(token, `/api/workspaces/${workspace}/documents/${item.doc_id}/source`, item.page_number)
            .catch((error: Error) => onError(error.message))}>
            {item.page_number ? `原文第 ${item.page_number} 页` : "查看原文"} <ExternalLink size={12} />
          </button>
          {item.table_id && <small>{item.table_id} · 行 {(item.row_index ?? 0) + 1}
            {item.col_index !== null ? ` · 列 ${item.col_index + 1}` : ""}</small>}
          <pre>{item.raw_content}</pre>
        </div>)}
      </section>
      <section><h3><FileCheck2 size={14} /> 动态验证</h3>
        {claim.dynamic.map((item) => <div key={item.id} className="evidence">
          <div className="badge-row"><Badge status={item.is_stale ? "stale" : item.exit_code === 0 ? "passed" : "failed"} />
            <span>退出码 {item.exit_code}</span></div>
          <code className="digest" title={item.workspace_tree_hash}>{item.workspace_tree_hash}</code>
          <pre>{item.stdout_snippet}</pre>
          <button onClick={() => {
            void fetch(item.log_url, { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" })
              .then((response) => {
                if (!response.ok) throw new Error("无法读取测试日志");
                return response.text();
              })
              .then((text) => setLogs((previous) => ({ ...previous, [item.id]: text })))
              .catch((error: Error) => onError(error.message));
          }}>
            打开完整测试日志
          </button>
          {item.id in logs && <pre aria-label="完整测试日志">{logs[item.id] || "日志为空"}</pre>}
        </div>)}
      </section>
      <section><h3>人工修订</h3>
        {claim.history.map((item, index) => <p className="muted" key={index}>{item.reviewer_id} · {labels[item.new_status]} · {item.note}</p>)}
        <form onSubmit={(e) => { e.preventDefault(); if (note.trim()) void onRevision(claim.id, status, note.trim()).then(() => setNote("")); }}>
          <select aria-label="人工判定" value={status} onChange={(e) => setStatus(e.target.value)}>
            {["verified", "missing_condition", "conflict", "stale_evidence", "ungrounded"].map((key) => <option key={key} value={key}>{labels[key]}</option>)}
          </select>
          <input aria-label="修订说明" value={note} maxLength={1000} onChange={(e) => setNote(e.target.value)} placeholder="记录人工复核说明" />
          <button disabled={!note.trim()}>保存修订</button>
        </form>
      </section>
    </details>)}
  </div>;
}
