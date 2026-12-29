import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import { call, type Row, useAction, useData } from "../api";
import { Button, Empty, Loading, Page, Problem, Progress, Status } from "../ui";
import { RunView } from "./Run";

export function Swarm() {
  const { data, error } = useData<Row[]>("/runs?kind=command&limit=40", /^(run|task)\./);
  const [params, setParams] = useSearchParams();
  const [text, setText] = useState("");
  const act = useAction();
  if (!data) return <Loading error={error} />;
  const swarms = data.filter((r) => r.tasks.length > 1);
  const id = params.get("run") ?? swarms.find((r) => ["running", "waiting_approval", "paused"].includes(r.status))?.id ?? swarms[0]?.id;
  const current = swarms.find((r) => r.id === id);
  return (
    <Page title="Swarm Room" intro="Agents working on one plan together. Tasks in the same column can run at the same time; arrows show who waits for whom.">
      {!id ? (
        <Empty action={<Link to="/command" className="font-medium text-accent hover:underline">Give Winchester something big</Link>}>No multi-agent work yet. Any plan with more than one task shows up here.</Empty>
      ) : (
        <>
          <div className="flex gap-2 overflow-x-auto pb-1">
            {swarms.slice(0, 12).map((r) => (
              <button key={r.id} type="button" aria-pressed={r.id === id} onClick={() => setParams({ run: r.id })} className={`flex w-64 shrink-0 items-center gap-3 rounded-lg border px-3 py-2 text-left ${r.id === id ? "border-accent bg-wash" : "border-line bg-sheet"}`}>
                <Progress tasks={r.tasks} size={34} />
                <span className="min-w-0"><span className="block truncate font-medium">{r.title}</span><Status value={r.status} /></span>
              </button>
            ))}
          </div>
          {current && ["running", "waiting_approval", "paused"].includes(current.status) && (
            <form
              className="flex gap-2"
              onSubmit={async (e) => {
                e.preventDefault();
                if (await act.run(() => call("POST", `/runs/${id}/messages`, { text }))) setText("");
              }}
            >
              <input required aria-label="Message to every agent" value={text} onChange={(e) => setText(e.target.value)} placeholder="Tell every agent something" />
              <Button type="submit" disabled={act.busy}>Send to all</Button>
            </form>
          )}
          <Problem>{act.error}</Problem>
          <RunView key={id} id={id} compact />
        </>
      )}
    </Page>
  );
}
