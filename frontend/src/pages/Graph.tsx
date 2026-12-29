import { Background, Controls, Handle, MarkerType, type NodeProps, Position, ReactFlow } from "@xyflow/react";
import { useMemo } from "react";
import type { Row } from "../api";
import { Status } from "../ui";

const W = 230;

function TaskNode({ data }: NodeProps) {
  const t = data.task as Row;
  const edge = t.status === "running" ? "border-accent" : ["failed", "blocked"].includes(t.status) ? "border-rose" : t.status === "waiting_approval" ? "border-amber" : data.selected ? "border-accent" : "border-line";
  return (
    <button type="button" aria-pressed={!!data.selected} className={`nopan block cursor-pointer rounded-lg border-2 bg-sheet px-3 py-2 text-left ${edge} ${data.selected ? "ring-2 ring-accent" : ""}`} style={{ width: W }}>
      <Handle type="target" position={Position.Left} className="!bg-soft" isConnectable={false} />
      <div className="mb-1.5 leading-snug font-medium">{t.title}</div>
      <Status value={t.status} />
      <Handle type="source" position={Position.Right} className="!bg-soft" isConnectable={false} />
    </button>
  );
}
const nodeTypes = { task: TaskNode };

/** The plan as a dependency graph. Tasks in the same column can run at the same time. */
export function Graph({ tasks, selected, onSelect, height = 380 }: { tasks: Row[]; selected?: string; onSelect: (key: string) => void; height?: number }) {
  const { nodes, edges } = useMemo(() => {
    const depth: Record<string, number> = {};
    const byKey = Object.fromEntries(tasks.map((t) => [t.key, t]));
    const level = (k: string): number => (depth[k] ??= byKey[k]?.depends_on.length ? 1 + Math.max(...byKey[k].depends_on.map(level)) : 0);
    tasks.forEach((t) => level(t.key));
    const columns: Record<number, Row[]> = {};
    tasks.forEach((t) => (columns[depth[t.key]] ??= []).push(t));
    const tallest = Math.max(...Object.values(columns).map((c) => c.length), 1);
    return {
      nodes: tasks.map((t) => {
        const col = columns[depth[t.key]];
        return { id: t.key, type: "task", position: { x: depth[t.key] * (W + 70), y: (col.indexOf(t) + (tallest - col.length) / 2) * 104 }, data: { task: t, selected: t.key === selected }, width: W, initialHeight: 76, draggable: false };
      }),
      edges: tasks.flatMap((t) => t.depends_on.map((d: string) => ({ id: `${d}-${t.key}`, source: d, target: t.key, animated: t.status === "running", markerEnd: { type: MarkerType.ArrowClosed } }))),
    };
  }, [tasks, selected]);
  return (
    <>
    <ul className="space-y-2 sm:hidden">
      {tasks.map((t) => (
        <li key={t.key}>
          <button type="button" aria-pressed={t.key === selected} onClick={() => onSelect(t.key)} className={`flex w-full items-center justify-between gap-3 rounded-lg border bg-sheet px-3 py-2 text-left ${t.key === selected ? "border-accent" : "border-line"}`}>
            <span className="font-medium">{t.title}</span>
            <Status value={t.status} />
          </button>
        </li>
      ))}
    </ul>
    <div style={{ height }} className="hidden rounded-lg border border-line bg-page sm:block">
      <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} onNodeClick={(_, n) => onSelect(n.id)} fitView fitViewOptions={{ padding: "24px", maxZoom: 1 }} minZoom={0.3} nodesFocusable={false} edgesFocusable={false} nodesConnectable={false} nodesDraggable={false} zoomOnScroll={false} preventScrolling={false}>
        <Background color="var(--line)" gap={22} />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
    </>
  );
}
