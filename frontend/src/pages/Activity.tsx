import { useEffect, useState } from "react";
import { Link } from "react-router";
import { ago, call, type Row, useAction, useData, useEvents } from "../api";
import { Button, Empty, List, Page, Problem, Section } from "../ui";
import { ApprovalCard } from "./Approvals";

const FILTERS: [string, string][] = [["", "Everything"], ["run.", "Runs"], ["tool.", "Tools"], ["approval.", "Approvals"], ["outcome.", "Outcomes"], ["schedule.", "Schedules"], ["agent.", "Agents"], ["memory.", "Memory"], ["settings.", "Settings"]];

export function ActivityPage() {
  const approvals = useData<Row[]>("/approvals", /^(approval|run)\./);
  const [filter, setFilter] = useState("");
  const [rows, setRows] = useState<Row[] | null>(null);
  const [more, setMore] = useState(false);
  const act = useAction();
  const { run } = act;
  const page = (before?: number) => call<Row[]>("GET", `/events?type=${filter}${before ? `&before=${before}` : ""}`);
  useEffect(() => {
    let live = true;
    setRows(null);
    void run(async () => {
      const r = await call<Row[]>("GET", `/events?type=${filter}`);
      if (live) {
        setRows(r);
        setMore(r.length === 60);
      }
    });
    return () => void (live = false);
  }, [filter, run]);
  useEvents((e) => {
    if (e.id && e.type.startsWith(filter)) setRows((r) => (r && !r.some((x) => x.id === e.id) ? [e, ...r] : r));
  });
  return (
    <Page title="Activity" intro="Everything Winchester does is recorded here as it happens.">
      <Section title="Waiting for your approval">
        {approvals.data?.length ? <div className="space-y-4">{approvals.data.map((a) => <ApprovalCard key={a.id} a={a} showRun />)}</div> : <Empty>Nothing is waiting. Anything that would leave this Mac or change your files outside the rules stops here first.</Empty>}
      </Section>
      <Section
        title="Log"
        actions={<label className="flex items-center gap-2 text-sm">Show<select className="w-auto" value={filter} onChange={(e) => setFilter(e.target.value)}>{FILTERS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>}
      >
        <Problem>{act.error}</Problem>
        {rows?.length ? (
          <>
            <List>
              {rows.map((e) => (
                <li key={e.id} className="flex gap-4 px-4 py-2">
                  <span className="min-w-0 flex-1 break-words">{e.run_id ? <Link className="hover:underline" to={`/runs/${e.run_id}`}>{e.summary}</Link> : e.summary}</span>
                  <time dateTime={e.at} title={new Date(e.at).toLocaleString()} className="text-sm whitespace-nowrap text-soft">{ago(e.at)}</time>
                </li>
              ))}
            </List>
            {more && <Button className="mt-3" onClick={() => act.run(async () => { const r = await page(rows[rows.length - 1].id); setRows([...rows, ...r]); setMore(r.length === 60); })}>Show older</Button>}
          </>
        ) : rows && <Empty>Nothing recorded yet.</Empty>}
      </Section>
    </Page>
  );
}
