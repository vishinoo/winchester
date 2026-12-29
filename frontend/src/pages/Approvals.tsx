import { useState } from "react";
import { Link } from "react-router";
import { ago, call, type Row, useAction } from "../api";
import { Button, Problem, Sheet, Tier } from "../ui";

export function ApprovalCard({ a, showRun }: { a: Row; showRun?: boolean }) {
  const [note, setNote] = useState("");
  const { busy, error, run } = useAction();
  const decide = (approve: boolean) => run(() => call("POST", `/approvals/${a.id}`, { approve, note }));
  return (
    <Sheet className="border-amber p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="break-all">{a.tool}</h3>
        <Tier value={a.tier} />
      </div>
      <p className="mt-1 text-soft">{a.reason}</p>
      <dl className="mt-3 space-y-2 rounded-md bg-page p-3">
        {Object.entries(a.args).map(([k, v]) => (
          <div key={k}>
            <dt className="text-sm text-soft">{k.replaceAll("_", " ")}</dt>
            <dd className="max-h-60 overflow-auto break-words whitespace-pre-wrap">{typeof v === "string" ? v : JSON.stringify(v, null, 2)}</dd>
          </div>
        ))}
        {!Object.keys(a.args).length && <p className="text-soft">No details were given.</p>}
      </dl>
      <p className="mt-2 text-sm text-soft">
        {showRun && <>For <Link className="text-accent underline" to={`/runs/${a.run_id}`}>{a.run_title}</Link>. </>}
        Asked {ago(a.created_at)}. Approving allows exactly this, once.
      </p>
      <label className="mt-3 block">
        <span className="sr-only">Note to the agent</span>
        <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Note to the agent, if you decline" />
      </label>
      <Problem>{error}</Problem>
      <div className="mt-3 flex gap-2">
        <Button tone="main" disabled={busy} onClick={() => decide(true)}>Approve once</Button>
        <Button tone="danger" disabled={busy} onClick={() => decide(false)}>Decline</Button>
      </div>
    </Sheet>
  );
}
