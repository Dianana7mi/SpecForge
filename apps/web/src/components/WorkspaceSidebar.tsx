"use client";

import { Archive, CirclePlus, FileText, FolderOpen, History, Upload } from "lucide-react";
import { useRef, useState } from "react";
import type { Document, Run, Workspace } from "@/lib/api";

export const labels: Record<string, string> = {
  pending: "排队中", processing: "解析中", ready: "已入库", failed: "失败", running: "运行中",
  waiting_approval: "等待审批", completed: "已完成", degraded: "需处理", unverified: "待验证",
  passed: "测试通过", stale: "已失效", verified: "已验证", stale_evidence: "证据已失效",
  missing_condition: "条件缺失", conflict: "规范冲突", ungrounded: "缺少实测",
  approved: "已批准", rejected: "已拒绝",
};

export function Badge({ status }: { status: string }) {
  return <span className={`badge badge-${status}`}>{labels[status] || status}</span>;
}

type Props = {
  items: Workspace[]; active: string; documents: Document[]; runs: Run[]; run: string;
  onWorkspace: (id: string) => void; onRun: (id: string) => void;
  onCreate: (name: string) => Promise<void>; onUpload: (file: File, version: string) => Promise<void>;
  connected: boolean;
};

export default function WorkspaceSidebar(p: Props) {
  const file = useRef<HTMLInputElement>(null);
  const [name, setName] = useState("");
  const [version, setVersion] = useState("1");
  return <aside className="sidebar">
    <section className="sidebar-section">
      <h2><FolderOpen size={16} /> 工作区</h2>
      <select aria-label="选择工作区" value={p.active} onChange={(e) => p.onWorkspace(e.target.value)}>
        <option value="">选择工作区</option>
        {p.items.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select>
      <form className="inline" onSubmit={(e) => { e.preventDefault(); if (name.trim()) void p.onCreate(name.trim()).then(() => setName("")); }}>
        <input aria-label="工作区名称" placeholder="新工作区名称" value={name} maxLength={128} onChange={(e) => setName(e.target.value)} />
        <button aria-label="创建工作区" className="icon-button" disabled={!p.connected || !name.trim()}><CirclePlus size={17} /></button>
      </form>
    </section>
    <section className="sidebar-section">
      <h2><Archive size={16} /> 规范库</h2>
      {p.documents.map((doc) => <div key={doc.id} className="document" data-testid="spec-document">
        <FileText size={16} /><span className="truncate" title={doc.title}>{doc.title}<small>v{doc.doc_version}</small></span>
        <Badge status={doc.ingest_status} />
      </div>)}
      {p.documents.length === 0 && <p className="muted">上传变更依据，支持 PDF、DOCX 和 Markdown。</p>}
      <label className="mini-label">文档版本<input value={version} maxLength={64} onChange={(e) => setVersion(e.target.value)} /></label>
      <input id="spec-file" data-testid="spec-file" ref={file} hidden type="file" accept=".pdf,.docx,.md" onChange={(e) => {
        const item = e.target.files?.[0]; if (item) void p.onUpload(item, version);
        e.target.value = "";
      }} />
      <button className="upload" disabled={!p.active || !version} onClick={() => file.current?.click()}><Upload size={15} /> 上传规范</button>
    </section>
    <section className="sidebar-section history">
      <h2><History size={16} /> 任务历史</h2>
      {p.runs.map((run) => <button type="button" key={run.id} className={`history-row ${run.id === p.run ? "selected" : ""}`} onClick={() => p.onRun(run.id)}>
        <span className="truncate">{run.user_query}</span>
        <span className="badge-row"><Badge status={run.task_status} /><Badge status={run.verification_status} /></span>
      </button>)}
    </section>
  </aside>;
}
