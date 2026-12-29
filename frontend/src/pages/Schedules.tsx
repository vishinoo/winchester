import { type FormEvent, useState } from "react";
import { Link } from "react-router";
import { call, lasted, type Row, time, useAction, useData } from "../api";
import { Button, Dialog, Empty, Field, Loading, Page, Problem, Sheet, Status } from "../ui";

const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

function describe(s: Row, triggers: Record<string, string>) {
  if (s.kind === "event") return `When: ${triggers[s.expr]?.toLowerCase() ?? s.expr}`;
  if (s.kind === "once") return "One time";
  if (s.kind === "interval") {
    const n = Number(s.expr);
    const [v, u] = n % 86400 === 0 ? [n / 86400, "day"] : n % 3600 === 0 ? [n / 3600, "hour"] : [n / 60, "minute"];
    return `Every ${v === 1 ? u : `${v} ${u}s`}`;
  }
  const m = /^(\d+) (\d+) \* \* (\*|\d|1-5)$/.exec(s.expr);
  if (!m) return `Cron ${s.expr}`;
  const at = `${m[2].padStart(2, "0")}:${m[1].padStart(2, "0")}`;
  return m[3] === "*" ? `Every day at ${at}` : m[3] === "1-5" ? `Weekdays at ${at}` : `Every ${DAYS[+m[3] % 7]} at ${at}`;
}

function ScheduleForm({ s, triggers, zone, onDone }: { s?: Row; triggers: Record<string, string>; zone: string; onDone: () => void }) {
  const agents = useData<Row[]>("/agents");
  const goals = useData<Row[]>("/goals");
  const simple = s?.kind === "cron" ? /^(\d+) (\d+) \* \* (\*|\d|1-5)$/.exec(s.expr) : null;
  const [f, setF] = useState<Row>({
    name: s?.name ?? "", when: s ? (s.kind === "cron" ? (simple ? "weekly" : "cron") : s.kind) : "weekly", day: simple?.[3] ?? "1", at: simple ? `${simple[2].padStart(2, "0")}:${simple[1].padStart(2, "0")}` : "09:00",
    cron: s?.kind === "cron" ? s.expr : "0 9 * * 1", once: s?.kind === "once" ? s.expr.slice(0, 16) : "", hours: s?.kind === "interval" ? String(Number(s.expr) / 3600) : "24", event: s?.kind === "event" ? s.expr : Object.keys(triggers)[0],
    timezone: s?.timezone ?? zone, action: s?.action ?? "command", prompt: s?.prompt ?? "", agent_id: s?.agent_id ?? "", goal_id: s?.goal_id ?? "", missed_policy: s?.missed_policy ?? "run_once",
  });
  const { busy, error, run } = useAction();
  const set = (k: string) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  const save = async (e: FormEvent) => {
    e.preventDefault();
    const [h, m] = f.at.split(":").map(Number);
    const [kind, expr] = f.when === "weekly" ? ["cron", `${m} ${h} * * ${f.day}`] : f.when === "cron" ? ["cron", f.cron.trim()] : f.when === "once" ? ["once", f.once] : f.when === "interval" ? ["interval", String(Math.round(Number(f.hours) * 3600))] : ["event", f.event];
    const body = { name: f.name, kind, expr, timezone: f.timezone, action: f.action, prompt: f.prompt, agent_id: f.action === "agent" ? f.agent_id || null : null, goal_id: f.goal_id || null, missed_policy: f.missed_policy };
    if (await run(() => call(s ? "PUT" : "POST", s ? `/schedules/${s.id}` : "/schedules", body))) onDone();
  };
  const ready = agents.data?.filter((a) => a.status === "deployed") ?? [];
  return (
    <form onSubmit={save} className="space-y-4">
      <Field label="Name"><input required value={f.name} onChange={set("name")} /></Field>
      <Field label="What should run?">
        <select value={f.action} onChange={set("action")}>
          <option value="command">A request to Winchester</option>
          <option value="agent">One of my agents</option>
          <option value="review">A pipeline review from recorded outcomes</option>
        </select>
      </Field>
      {f.action === "agent" && (
        <Field label="Agent" hint={agents.data && !ready.length ? "No agent is deployed yet." : undefined}>
          <select required value={f.agent_id} onChange={set("agent_id")}><option value="">Choose</option>{ready.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select>
        </Field>
      )}
      {f.action !== "review" && <Field label={f.action === "agent" ? "What to tell the agent" : "Request"}><textarea required rows={3} value={f.prompt} onChange={set("prompt")} /></Field>}
      <Field label="Goal"><select value={f.goal_id} onChange={set("goal_id")}><option value="">{f.action === "review" ? "All active goals" : "None"}</option>{goals.data?.map((g) => <option key={g.id} value={g.id}>{g.title}</option>)}</select></Field>
      <Field label="When">
        <select value={f.when} onChange={set("when")}>
          <option value="weekly">Every day or week</option><option value="interval">Every few hours</option><option value="once">One time</option><option value="event">When something happens</option><option value="cron">Cron pattern</option>
        </select>
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        {f.when === "weekly" && (
          <>
            <Field label="Day"><select value={f.day} onChange={set("day")}><option value="*">Every day</option><option value="1-5">Weekdays</option>{DAYS.map((d, i) => <option key={d} value={i}>{d}</option>)}</select></Field>
            <Field label="Time"><input required type="time" value={f.at} onChange={set("at")} /></Field>
          </>
        )}
        {f.when === "interval" && <Field label="Hours between runs"><input required type="number" min="0.05" step="any" value={f.hours} onChange={set("hours")} /></Field>}
        {f.when === "once" && <Field label="Date and time"><input required type="datetime-local" value={f.once} onChange={set("once")} /></Field>}
        {f.when === "cron" && <Field label="Pattern" hint="Minute, hour, day, month, weekday"><input required value={f.cron} onChange={set("cron")} /></Field>}
        {f.when === "event" && <Field label="Event"><select value={f.event} onChange={set("event")}>{Object.entries(triggers).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></Field>}
        {f.when !== "event" && f.when !== "interval" && <Field label="Timezone"><input required value={f.timezone} onChange={set("timezone")} /></Field>}
      </div>
      {f.when !== "event" && (
        <Field label="If this Mac was asleep or Winchester was closed">
          <select value={f.missed_policy} onChange={set("missed_policy")}><option value="run_once">Run once when it is back</option><option value="skip">Skip it</option><option value="run_all">Run every missed time, up to 10</option></select>
        </Field>
      )}
      <Problem>{error}</Problem>
      <Button type="submit" tone="main" disabled={busy}>Save schedule</Button>
    </form>
  );
}

export function Schedules() {
  const { data, error } = useData("/schedules", /^(schedule|run)\./);
  const [form, setForm] = useState<Row | true | null>(null);
  const [gone, setGone] = useState<Row | null>(null);
  const act = useAction();
  if (!data) return <Loading error={error} />;
  const does = (s: Row, a: string) => act.run(() => call("POST", `/schedules/${s.id}/${a}`));
  return (
    <Page title="Schedules" intro="Scheduled work follows the same rules as everything else: anything sent outside still waits for you." actions={<Button tone="main" onClick={() => setForm(true)}>Add a schedule</Button>}>
      <Problem>{act.error}</Problem>
      {data.schedules.length ? data.schedules.map((s: Row) => (
        <Sheet key={s.id} className="p-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h3>{s.name}</h3>
              <p className="text-soft">{describe(s, data.triggers)}{s.kind === "cron" ? ` (${s.timezone})` : ""}</p>
              <p className="text-sm text-soft">
                {s.status === "active" && s.next_run_at ? `Next: ${time(s.next_run_at)}. ` : ""}{s.last_run_at ? `Last: ${time(s.last_run_at)}.` : "Has not run yet."}
              </p>
            </div>
            <Status value={s.status} />
          </div>
          <div className="mt-3 flex flex-wrap gap-2">
            <Button small disabled={act.busy} onClick={() => does(s, "run")}>Run now</Button>
            {s.status === "active" && <Button small disabled={act.busy} onClick={() => does(s, "pause")}>Pause</Button>}
            {s.status === "paused" && <Button small disabled={act.busy} onClick={() => does(s, "resume")}>Resume</Button>}
            <Button small onClick={() => setForm(s)}>Edit</Button>
            <Button small tone="danger" onClick={() => setGone(s)}>Delete</Button>
          </div>
          {s.runs.length > 0 && (
            <ul className="mt-4 divide-y divide-line border-t border-line text-sm">
              {s.runs.map((r: Row) => (
                <li key={r.id} className="flex flex-wrap items-center gap-3 py-2">
                  <Link className="text-accent underline" to={`/runs/${r.id}`}>{time(r.created_at)}</Link>
                  <span className="min-w-0 flex-1 truncate text-soft">{r.status_detail}</span>
                  <span className="text-soft">{lasted(r.started_at, r.finished_at)}{r.cost_usd ? `, $${r.cost_usd.toFixed(3)}` : r.cost_usd === null ? ", cost unknown" : ""}</span>
                  <Status value={r.status} />
                </li>
              ))}
            </ul>
          )}
        </Sheet>
      )) : <Empty>Nothing is scheduled. Good first schedules are a weekly pipeline review or a Monday research brief.</Empty>}
      {form && <Dialog title={form === true ? "Add a schedule" : "Edit schedule"} onClose={() => setForm(null)}><ScheduleForm s={form === true ? undefined : form} triggers={data.triggers} zone={data.timezone} onDone={() => setForm(null)} /></Dialog>}
      {gone && <Dialog title={`Delete “${gone.name}”?`} onClose={() => setGone(null)}><p className="mb-4">It will stop running. Past runs stay in Activity.</p><Button tone="danger" onClick={async () => { if (await act.run(() => call("DELETE", `/schedules/${gone.id}`))) setGone(null); }}>Delete schedule</Button></Dialog>}
    </Page>
  );
}
