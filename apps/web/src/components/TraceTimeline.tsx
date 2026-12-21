import type { TraceEvent } from "@/lib/api";

const titles: Record<string, string> = {
  "run.started": "任务已启动", "node.transition": "节点流转", "rag.retrieved": "召回规范证据",
  "approval.required": "等待审批", "approval.resolved": "审批已处理", "tool.proposed": "工具提案",
  "tool.receipt": "执行收据", "evidence.invalidated": "测试证据失效", "sandbox.completed": "沙箱结束",
  "audit.completed": "报告生成", "run.recovered": "从检查点恢复", "run.completed": "任务完成",
  "precheck.flagged": "规范兼容性拦截", "run.degraded": "降级", "run.error": "执行失败",
};
export default function TraceTimeline({ events, budget }: { events: TraceEvent[]; budget?: Record<string, number> }) {
  const visible = events.filter((event) => event.type !== "token.delta").toReversed();
  return <div className="tab-body">
    {budget && <div className="budget"><span>工具调用 <strong>{budget.used_tool_calls ?? 0}</strong></span>
      <span>Token <strong>{budget.used_tokens ?? 0}</strong></span></div>}
    {visible.length === 0 && <p className="muted">选择任务后查看节点和工具执行记录。</p>}
    <ol className="timeline">{visible.map((event) => <li key={event.seq}>
      <details><summary><strong>{titles[event.type] || event.type}</strong>
        <time>{new Date(event.ts).toLocaleTimeString("zh-CN", { hour12: false })}</time></summary>
        <pre>{JSON.stringify(event.payload, null, 2)}</pre>
      </details>
    </li>)}</ol>
  </div>;
}
