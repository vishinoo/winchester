import { type FormEvent, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { call, day, money, type Row, today, useAction, useData } from "../api";
import { Button, Dialog, Empty, Field, List, Loading, Page, Problem, RunRow, Section, Sheet, Status } from "../ui";
import { CommandBox } from "./Command";
import { GoalMeter } from "./Home";

function GoalForm({ goal, onDone }: { goal?: Row; onDone: (g?: Row) => void }) {
  const [f, setF] = useState<Row>({
    title: "", outcome: "", metric: "", unit: "USD", target_value: "", period: "year", deadline: "", constraints: "", status: "active",
    ...(goal ? Object.fromEntries(["title", "outcome", "metric", "unit", "target_value", "period", "deadline", "constraints", "status"].map((k) => [k, goal[k] ?? ""])) : {}),
  });
  const { busy, error, run } = useAction();
  const set = (k: string) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  const save = async (e: FormEvent) => {
    e.preventDefault();
    const body = { ...f, target_value: f.target_value === "" ? null : Number(f.target_value), deadline: f.deadline || null };
    const r = await run(() => call(goal ? "PUT" : "POST", goal ? `/goals/${goal.id}` : "/goals", body));
    if (r) onDone(r);
  };
  return (
    <form onSubmit={save} className="space-y-4">
      <Field label="Goal"><input required minLength={2} value={f.title} onChange={set("title")} /></Field>
      <Field label="What will be true when it is reached?"><textarea rows={2} value={f.outcome} onChange={set("outcome")} /></Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Measure">
          <select value={f.metric} onChange={set("metric")}>
            <option value="">Count outcomes only</option>
            <option value="revenue">Revenue</option>
            <option value="profit">Profit</option>
            {f.metric && !["revenue", "profit"].includes(f.metric) && <option value={f.metric}>{f.metric}</option>}
          </select>
        </Field>
        <Field label="Target amount"><input type="number" min="0.01" step="any" value={f.target_value} onChange={set("target_value")} /></Field>
        <Field label="Counted over">
          <select value={f.period} onChange={set("period")}>
            <option value="year">A year</option>
            <option value="month">A month</option>
            <option value="total">All time</option>
          </select>
        </Field>
        <Field label="Target date"><input type="date" value={f.deadline} onChange={set("deadline")} /></Field>
      </div>
      <Field label="Limits and resources"><textarea rows={2} value={f.constraints} onChange={set("constraints")} /></Field>
      {goal && (
        <Field label="Status">
          <select value={f.status} onChange={set("status")}>
            <option value="active">Active</option>
            <option value="paused">Paused</option>
            <option value="achieved">Achieved</option>
            <option value="abandoned">Dropped</option>
          </select>
        </Field>
      )}
      <Problem>{error}</Problem>
      <Button type="submit" tone="main" disabled={busy}>Save goal</Button>
    </form>
  );
}

export function Goals() {
  const { data, error } = useData<Row[]>("/goals", /^(goal|outcome)\./);
  const [adding, setAdding] = useState(false);
  const go = useNavigate();
  if (!data) return <Loading error={error} />;
  return (
    <Page title="Goals" intro="Each goal is measured by outcomes you record, not by how busy the agents are." actions={<Button tone="main" onClick={() => setAdding(true)}>Add a goal</Button>}>
      {data.length ? (
        <div className="grid gap-4 sm:grid-cols-2">
          {data.map((g) => (
            <Link key={g.id} to={`/goals/${g.id}`} className="rounded-lg border border-line bg-sheet p-4 hover:border-accent">
              <div className="mb-3 flex items-start justify-between gap-3">
                <h3>{g.title}</h3>
                <Status value={g.status} />
              </div>
              <GoalMeter goal={g} />
            </Link>
          ))}
        </div>
      ) : (
        <Empty action={<Link to="/command" className="font-medium text-accent hover:underline">Describe a goal in Command</Link>}>
          No goals yet. Describing one in Command also gets you a plan. Adding one here just tracks it.
        </Empty>
      )}
      {adding && <Dialog title="Add a goal" onClose={() => setAdding(false)}><GoalForm onDone={(g) => g && go(`/goals/${g.id}`)} /></Dialog>}
    </Page>
  );
}

const KINDS: [string, string][] = [
  ["conversation", "Qualified conversation"], ["proposal", "Offer made"], ["customer", "Paying customer"], ["revenue", "Revenue"], ["cost", "Cost"], ["other", "Something else"],
];

function OutcomeForm({ goalId, onDone }: { goalId: string; onDone: () => void }) {
  const [f, setF] = useState({ kind: "conversation", value: "1", occurred_on: today(), note: "", evidence: "" });
  const { busy, error, run } = useAction();
  const cash = f.kind === "revenue" || f.kind === "cost";
  return (
    <form
      className="space-y-4"
      onSubmit={async (e) => {
        e.preventDefault();
        if (await run(() => call("POST", `/goals/${goalId}/outcomes`, { ...f, value: Number(f.value) }))) onDone();
      }}
    >
      <Field label="What happened?">
        <select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value, value: ["revenue", "cost"].includes(e.target.value) ? "" : "1" })}>
          {KINDS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
        </select>
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={cash ? "Amount in dollars" : "How many"}><input required type="number" min="0.01" step="any" value={f.value} onChange={(e) => setF({ ...f, value: e.target.value })} /></Field>
        <Field label="Date"><input required type="date" max={today()} value={f.occurred_on} onChange={(e) => setF({ ...f, occurred_on: e.target.value })} /></Field>
      </div>
      <Field label="Note"><input value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} /></Field>
      <Field label="Proof" hint="An invoice number, a link or who you spoke to."><input value={f.evidence} onChange={(e) => setF({ ...f, evidence: e.target.value })} /></Field>
      <Problem>{error}</Problem>
      <Button type="submit" tone="main" disabled={busy}>Record outcome</Button>
    </form>
  );
}

export function GoalDetail() {
  const { id } = useParams();
  const { data: g, error } = useData(`/goals/${id}`, /^(goal|outcome|project|run)\./);
  const [open, setOpen] = useState<"" | "edit" | "outcome" | "delete">("");
  const act = useAction();
  const go = useNavigate();
  if (!g) return <Loading error={error} />;
  const p = g.progress;
  return (
    <Page
      title={g.title}
      intro={g.outcome}
      actions={
        <>
          <Button tone="main" onClick={() => setOpen("outcome")}>Record an outcome</Button>
          <Button onClick={() => setOpen("edit")}>Edit</Button>
          <Button tone="danger" onClick={() => setOpen("delete")}>Delete</Button>
        </>
      }
    >
      <Sheet className="p-5">
        <GoalMeter goal={g} />
        {p.conversion_pct !== null && <p className="mt-1 text-sm text-soft">{p.conversion_pct}% of conversations became customers</p>}
        {g.constraints && <p className="mt-3 border-t border-line pt-3 text-sm"><span className="font-medium">Limits and resources: </span>{g.constraints}</p>}
      </Sheet>
      <Section title="Work on this goal"><CommandBox goalId={g.id} /></Section>
      <Section title="Outcomes">
        {g.outcomes.length ? (
          <List>
            {g.outcomes.map((o: Row) => (
              <li key={o.id} className="flex items-center gap-4 px-4 py-2.5">
                <span className="min-w-0 flex-1">
                  <span className="font-medium">{KINDS.find(([k]) => k === o.kind)?.[1]}{["revenue", "cost"].includes(o.kind) ? `, ${money(o.value)}` : o.value !== 1 ? `, ${o.value}` : ""}</span>
                  <span className="block text-sm break-words text-soft">{[o.note, o.evidence].filter(Boolean).join(". ")}</span>
                </span>
                <span className="text-sm text-soft">{day(o.occurred_on)}</span>
                <Button small tone="quiet" onClick={() => act.run(() => call("DELETE", `/outcomes/${o.id}`))}>Remove</Button>
              </li>
            ))}
          </List>
        ) : (
          <Empty>Record your first real conversation, customer or payment to start measuring.</Empty>
        )}
        <Problem>{act.error}</Problem>
      </Section>
      {g.projects.length > 0 && (
        <Section title="Projects">
          <List>
            {g.projects.map((x: Row) => (
              <li key={x.id}><Link to={`/projects/${x.id}`} className="flex justify-between gap-3 px-4 py-3 hover:bg-wash/50"><span className="font-medium">{x.title}</span><Status value={x.status} /></Link></li>
            ))}
          </List>
        </Section>
      )}
      {g.runs.length > 0 && <Section title="Agent work"><List>{g.runs.map((r: Row) => <RunRow key={r.id} run={r} />)}</List></Section>}
      {open === "edit" && <Dialog title="Edit goal" onClose={() => setOpen("")}><GoalForm goal={g} onDone={() => setOpen("")} /></Dialog>}
      {open === "outcome" && <Dialog title="Record an outcome" onClose={() => setOpen("")}><OutcomeForm goalId={g.id} onDone={() => setOpen("")} /></Dialog>}
      {open === "delete" && (
        <Dialog title="Delete this goal?" onClose={() => setOpen("")}>
          <p className="mb-4">This also deletes its {g.outcomes.length} recorded outcomes. Projects and past work stay.</p>
          <Button tone="danger" onClick={async () => (await act.run(() => call("DELETE", `/goals/${g.id}`))) && go("/goals")}>Delete goal</Button>
        </Dialog>
      )}
    </Page>
  );
}
