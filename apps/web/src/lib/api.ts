export type Workspace = { id: string; name: string; current_tree_hash: string; bm25_index_version: number };
export type Document = { id: string; title: string; doc_version: string; ingest_status: string };
export type Run = {
  id: string; workspace_id: string; user_query: string; task_status: string; verification_status: string;
  model_name: string; provider_protocol: string; budget_used: Record<string, number>; created_at: string;
};
export type Ticket = {
  id: string; call_id: string; tool_name: string; permission_scope: string; param_digest: string;
  decision: string; payload_preview: { path?: string; diff?: string; command?: string[]; image?: string; workspace_tree_hash?: string };
};
export type TraceEvent = { event_id: string; seq: number; type: string; ts: string; payload: Record<string, unknown> };
export type Evidence = {
  id: string; doc_id: string; page_number: number; table_id: string | null;
  row_index: number | null; col_index: number | null; raw_content: string;
};
export type Verification = {
  id: string; exit_code: number; passed_count: number; failed_count: number; is_stale: boolean;
  workspace_tree_hash: string; log_url: string; stdout_snippet: string;
};
export type Claim = {
  id: string; claim_text: string; verify_status: string; history: { reviewer_id: string; note: string; new_status: string }[];
  static: Evidence[]; dynamic: Verification[];
};
export type Audit = { claims: Claim[]; all_verified: boolean; verification: Verification[] };

export async function request<T>(token: string, url: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  headers.set("Authorization", `Bearer ${token}`);
  if (init?.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json");
  const response = await fetch(url, { ...init, headers, cache: "no-store" });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const detail = body?.detail;
    throw new Error(typeof detail === "string" ? detail : detail?.message || `请求失败（${response.status}）`);
  }
  return response.json() as Promise<T>;
}

export async function openArtifact(token: string, url: string, page?: number) {
  const response = await fetch(url, { headers: { Authorization: `Bearer ${token}` } });
  if (!response.ok) throw new Error("无法读取来源文件");
  const href = URL.createObjectURL(await response.blob());
  window.open(`${href}${page ? `#page=${page}` : ""}`, "_blank", "noopener,noreferrer");
  setTimeout(() => URL.revokeObjectURL(href), 120000);
}
