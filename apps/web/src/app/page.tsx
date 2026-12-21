"use client";

import { Activity, Blocks, CheckCircle2, KeyRound, ListTree, RotateCcw, Shield, SquareStack } from "lucide-react";
import { useEffect, useState } from "react";
import ApprovalCard from "@/components/ApprovalCard";
import ChatThread from "@/components/ChatThread";
import EvidenceAuditDrawer from "@/components/EvidenceAuditDrawer";
import TraceTimeline from "@/components/TraceTimeline";
import WorkspaceSidebar, { Badge } from "@/components/WorkspaceSidebar";
import { request, type Audit, type Document, type Run, type Ticket, type TraceEvent, type Workspace } from "@/lib/api";
import { subscribe } from "@/lib/sse";

const runEventStatus: Record<string, string> = {
  "run.completed": "completed", "run.degraded": "degraded", "run.error": "failed",
  "run.recovered": "running", "approval.required": "waiting_approval",
};

export default function Workbench() {
  const [token, setToken] = useState("");
  const [draftToken, setDraftToken] = useState("");
  const [authOpen, setAuthOpen] = useState(false);
  const [error, setError] = useState("");
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [workspace, setWorkspace] = useState("");
  const [documents, setDocuments] = useState<Document[]>([]);
  const [runs, setRuns] = useState<Run[]>([]);
  const [activeRun, setActiveRun] = useState("");
  const [approvals, setApprovals] = useState<Ticket[]>([]);
  const [events, setEvents] = useState<TraceEvent[]>([]);
  const [audit, setAudit] = useState<Audit | null>(null);
  const [tab, setTab] = useState<"trace" | "audit">("trace");
  const [protocol, setProtocol] = useState("chat_completions");
  const [intent, setIntent] = useState("");
  const [requesting, setRequesting] = useState(false);

  const selected = workspaces.find((item) => item.id === workspace);
  const event = events.findLast((entry) => entry.type in runEventStatus || entry.type === "approval.resolved");
  const eventStatus = event ? runEventStatus[event.type] : undefined;
  const visibleRuns = eventStatus ? runs.map((item) =>
    item.id === activeRun ? { ...item, task_status: eventStatus } : item) : runs;
  const run = visibleRuns.find((item) => item.id === activeRun);
  const prefix = `/api/workspaces/${workspace}`;
  const pending = approvals.filter((item) => item.decision === "pending");

  useEffect(() => {
    const current = sessionStorage.getItem("specforge.token") || "";
    setToken(current);
    setDraftToken(current);
    setAuthOpen(!current);
  }, []);

  useEffect(() => {
    if (!token) return;
    const controller = new AbortController();
    void request<Workspace[]>(token, "/api/workspaces", { signal: controller.signal })
      .then((items) => { setWorkspaces(items); setWorkspace((id) => items.some((x) => x.id === id) ? id : items[0]?.id || ""); })
      .catch((err: Error) => { if (!controller.signal.aborted) setError(err.message); });
    return () => controller.abort();
  }, [token]);

  useEffect(() => {
    if (!workspace || !token) return;
    const controller = new AbortController();
    const refresh = async () => {
      try {
        const [docs, history] = await Promise.all([
          request<Document[]>(token, `${prefix}/documents`, { signal: controller.signal }),
          request<Run[]>(token, `${prefix}/runs`, { signal: controller.signal }),
        ]);
        if (!controller.signal.aborted) { setDocuments(docs); setRuns(history); }
      } catch (err) { if (!controller.signal.aborted) setError((err as Error).message); }
    };
    void refresh();
    const timer = setInterval(refresh, 1600);
    return () => { controller.abort(); clearInterval(timer); };
  }, [prefix, token, workspace]);

  useEffect(() => {
    if (!activeRun || !token) return;
    const controller = new AbortController();
    const root = `/api/runs/${activeRun}`;
    const refresh = async () => {
      try {
        const [tickets, report] = await Promise.all([
          request<Ticket[]>(token, `${root}/approvals`, { signal: controller.signal }),
          request<Audit>(token, `${root}/audit`, { signal: controller.signal }),
        ]);
        if (!controller.signal.aborted) { setApprovals(tickets); setAudit(report); }
      } catch (err) { if (!controller.signal.aborted) setError((err as Error).message); }
    };
    void refresh();
    void subscribe(activeRun, token, controller.signal, (event) => {
      setEvents((history) => [...history, event]);
      if (["approval.required", "approval.resolved", "audit.completed", "sandbox.completed", "evidence.invalidated"].includes(event.type)) {
        void refresh();
      }
    }, setError);
    const timer = setInterval(refresh, 2200);
    return () => { controller.abort(); clearInterval(timer); };
  }, [activeRun, token]);

  function selectRun(id: string) {
    if (id && id === activeRun) return;
    setEvents([]); setApprovals([]); setAudit(null); setActiveRun(id);
  }

  async function mutate(action: () => Promise<void>) {
    setRequesting(true); setError("");
    try { await action(); } catch (err) { setError((err as Error).message); }
    finally { setRequesting(false); }
  }

  return <main className="app-shell">
    <header className="topbar">
      <div className="brand"><span className="brand-icon"><Blocks size={20} /></span>
        <div><strong>SpecForge</strong><small>研发工作台</small></div>
      </div>
      <div className="top-actions">
        {token && <span className="connection"><span /> 会话已连接</span>}
        <button className="icon-button" onClick={() => { setAuthOpen(!authOpen); setDraftToken(token); }}><KeyRound size={16} /> 访问令牌</button>
      </div>
    </header>
    {authOpen && <form className="auth-bar" onSubmit={(e) => {
      e.preventDefault();
      const next = draftToken.trim();
      sessionStorage.setItem("specforge.token", next);
      setToken(next); setWorkspace(""); setWorkspaces([]); setRuns([]); setDocuments([]); selectRun(""); setAuthOpen(false); setError("");
    }}>
      <label htmlFor="token">访问令牌</label>
      <input id="token" type="password" value={draftToken} onChange={(e) => setDraftToken(e.target.value)} placeholder="粘贴部署者签发的 Bearer Token" autoComplete="off" />
      <button className="primary">连接</button>
    </form>}
    {error && <div role="alert" className="notice"><span>{error}</span><button onClick={() => setError("")}>关闭</button></div>}
    <div className="workbench">
      <WorkspaceSidebar items={workspaces} active={workspace} documents={documents} runs={visibleRuns} run={activeRun} connected={!!token}
        onWorkspace={(id) => { setWorkspace(id); selectRun(""); setDocuments([]); setRuns([]); }}
        onRun={selectRun}
        onCreate={(name) => mutate(async () => {
          const item = await request<Workspace>(token, "/api/workspaces", { method: "POST", body: JSON.stringify({ name }) });
          setWorkspaces((items) => [...items, item]); setDocuments([]); setRuns([]); setWorkspace(item.id); selectRun("");
        })}
        onUpload={(file, version) => mutate(async () => {
          const form = new FormData(); form.set("file", file); form.set("doc_version", version);
          const item = await request<Document>(token, `${prefix}/documents`, { method: "POST", body: form });
          setDocuments((docs) => [item, ...docs.filter((doc) => doc.id !== item.id)]);
        })} />
      <section className="middle">
        <div className="workspace-header">
          <div><small>工作区</small><h1>{selected?.name || "未选择工作区"}</h1></div>
          <div className="badge-row">{run && <><Badge status={run.task_status} /><Badge status={run.verification_status} /></>}</div>
        </div>
        <div className="run-options">
          <label>任务类型 <select aria-label="任务类型" value={intent} onChange={(e) => setIntent(e.target.value)}>
            <option value="">自动判断</option><option value="spec_to_patch">按规范改代码</option>
            <option value="spec_qa">规范问答</option><option value="compliance_audit">合规整改</option><option value="bugfix">故障修复</option>
          </select></label>
          <label>模型协议 <select aria-label="模型协议" value={protocol} onChange={(e) => setProtocol(e.target.value)}>
            <option value="chat_completions">Chat Completions</option><option value="responses">Responses</option>
          </select></label>
          {run && run.task_status !== "completed" && <button disabled={requesting} onClick={() => void mutate(async () => {
            await request(token, `/api/runs/${run.id}/resume`, { method: "POST" });
          })}><RotateCcw size={14} /> 恢复</button>}
        </div>
        <ChatThread query={run?.user_query} events={events} disabled={!token || !workspace}
          busy={requesting || run?.task_status === "running"}
          onSend={(text) => mutate(async () => {
            const item = await request<Run>(token, `${prefix}/runs`, { method: "POST",
              body: JSON.stringify({ user_query: text, provider_protocol: protocol, ...(intent ? { intent_type: intent } : {}) }) });
            setRuns((list) => [item, ...list]); selectRun(item.id); setTab("trace");
          })} />
        {pending.length > 0 && <section className="approvals" aria-label="待审批">
          <h2><Shield size={15} /> 待审批</h2>
          {pending.map((item) => <ApprovalCard key={item.id} ticket={item} busy={requesting}
            onDecide={(id, decision) => mutate(async () => {
              await request(token, `/api/approvals/${id}/decision`, { method: "POST", body: JSON.stringify({ decision }) });
              setApprovals((tickets) => tickets.map((ticket) => ticket.id === id ? { ...ticket, decision } : ticket));
            })} />)}
        </section>}
        <div className="tool-receipts">{events.filter((item) => item.type === "tool.receipt").slice(-4).map((item) =>
          <span key={item.seq}><CheckCircle2 size={14} /><code>{String(item.payload.call_id || "")}</code><Badge status={String(item.payload.status)} /></span>)}</div>
      </section>
      <aside className="inspector">
        <div className="inspector-header"><Activity size={17} /><h2>运行观测</h2></div>
        <div className="tabs" role="tablist">
          <button role="tab" aria-selected={tab === "trace"} onClick={() => setTab("trace")}><ListTree size={15} /> Trace</button>
          <button role="tab" aria-selected={tab === "audit"} onClick={() => setTab("audit")}><SquareStack size={15} /> 证据审计</button>
        </div>
        {tab === "trace" ? <TraceTimeline events={events} budget={run?.budget_used} /> :
          <EvidenceAuditDrawer audit={audit} workspace={workspace} token={token} onError={setError}
            onRevision={(id, status, note) => mutate(async () => {
              await request(token, `/api/audit-claims/${id}/revision`, { method: "PATCH", body: JSON.stringify({ status, note }) });
              setAudit(await request<Audit>(token, `/api/runs/${activeRun}/audit`));
            })} />}
      </aside>
    </div>
  </main>;
}
