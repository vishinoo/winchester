import { type FormEvent, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { ago, call, type Row, useAction, useData } from "../api";
import { Button, Check, Dialog, Empty, Field, List, Loading, Page, Problem, Section, Sheet, Status, Tier } from "../ui";

type FieldRow = { name: string; type: string; description: string };
const TYPES: Record<string, string> = { text: "Text", list: "List", number: "Number", yes_no: "Yes or no", sources: "Sources" };

function toFields(schema: Row): FieldRow[] | null {
  const out: FieldRow[] = [];
  for (const [name, p] of Object.entries<Row>(schema.properties ?? {})) {
    const type = name === "sources" ? "sources" : p.type === "string" && !p.enum ? "text" : p.type === "array" && p.items?.type === "string" ? "list" : p.type === "number" ? "number" : p.type === "boolean" ? "yes_no" : "";
    if (!type || !schema.required?.includes(name)) return null; // a hand-written contract: edit it as JSON
    out.push({ name, type, description: p.description ?? "" });
  }
  return out;
}

function toSchema(fields: FieldRow[]): Row {
  const text = { type: "string", minLength: 1 };
  const base: Record<string, Row> = { text, list: { type: "array", items: text, minItems: 1, maxItems: 12 }, number: { type: "number" }, yes_no: { type: "boolean" }, sources: { type: "array", items: { type: "string" }, maxItems: 5 } };
  return { type: "object", properties: Object.fromEntries(fields.map((f) => [f.name, { ...base[f.type], ...(f.description ? { description: f.description } : {}) }])), required: fields.map((f) => f.name), additionalProperties: false };
}

const toggle = (l: string[], v: string) => (l.includes(v) ? l.filter((x) => x !== v) : [...l, v]);
const lines = (s: string) => s.split("\n").map((x) => x.trim()).filter(Boolean);

export function SpecForm({ initial, submit, label }: { initial: Row; submit: (spec: Row) => Promise<unknown>; label: string }) {
  const tools = useData<Row[]>("/tools", /^connector\./);
  const skills = useData<Row[]>("/skills", /^skill\./);
  const [f, setF] = useState<Row>(structuredClone(initial));
  const [fields, setFields] = useState(() => toFields(initial.output_schema));
  const [json, setJson] = useState(() => JSON.stringify(initial.output_schema, null, 2));
  const { busy, error, run, setError } = useAction();
  const test = f.tests[0] ?? { name: "Basic run", input: "", required_fields: [], must_contain: [], must_not_contain: [] };
  const setTest = (p: Row) => setF({ ...f, tests: [{ ...test, ...p }, ...f.tests.slice(1)] });
  const setField = (i: number, p: Partial<FieldRow>) => setFields(fields!.map((x, n) => (n === i ? { ...x, ...p } : x)));
  const save = async (e: FormEvent) => {
    e.preventDefault();
    let output_schema: Row;
    try {
      output_schema = fields ? toSchema(fields) : JSON.parse(json);
    } catch {
      setError("The output contract is not valid JSON.");
      return;
    }
    const names = Object.keys(output_schema.properties ?? {});
    const tests = f.tests.filter((t: Row) => t.input.trim()).map((t: Row) => ({ ...t, required_fields: t.required_fields.filter((x: string) => names.includes(x)) }));
    await run(() => submit({ ...f, output_schema, tests }));
  };
  return (
    <form onSubmit={save} className="space-y-6">
      <Field label="Name"><input required maxLength={80} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
      <Field label="Mission" hint="What it does, how, and what it must avoid."><textarea required minLength={10} rows={5} value={f.mission} onChange={(e) => setF({ ...f, mission: e.target.value })} /></Field>
      <fieldset>
        <legend className="mb-1 font-medium">What it returns every time</legend>
        <p className="mb-2 text-sm text-soft">Work that does not fit this contract is rejected.</p>
        {fields ? (
          <div className="space-y-2">
            {fields.map((x, i) => (
              <div key={i} className="grid grid-cols-[1fr_7.5rem_auto] gap-2 sm:grid-cols-[1fr_7.5rem_1.4fr_auto]">
                <input required pattern="[a-z][a-z0-9_]*" title="Lowercase letters, numbers and _" aria-label="Field name" value={x.name} onChange={(e) => setField(i, { name: e.target.value })} placeholder="field_name" />
                <select aria-label="Field type" value={x.type} onChange={(e) => setField(i, { type: e.target.value })}>{Object.entries(TYPES).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
                <input className="col-span-3 row-start-2 sm:col-span-1 sm:row-start-auto" aria-label="Field description" value={x.description} onChange={(e) => setField(i, { description: e.target.value })} placeholder="What goes here" />
                <Button small tone="quiet" disabled={fields.length === 1} onClick={() => setFields(fields.filter((_, n) => n !== i))}>Remove</Button>
              </div>
            ))}
            <Button small onClick={() => setFields([...fields, { name: "", type: "text", description: "" }])}>Add a field</Button>
          </div>
        ) : <textarea aria-label="Output contract as JSON Schema" rows={10} className="font-mono text-sm" value={json} onChange={(e) => setJson(e.target.value)} />}
      </fieldset>
      <fieldset>
        <legend className="mb-2 font-medium">Tools it may use</legend>
        <div className="space-y-2">
          {tools.data?.filter((t) => t.tier !== "high_impact").map((t) => (
            <Check key={t.name} label={<>{t.name} <Tier value={t.tier} /></>} hint={t.description} checked={f.tools.includes(t.name)} onChange={() => setF({ ...f, tools: toggle(f.tools, t.name) })} />
          ))}
          {f.tools.filter((n: string) => tools.data && !tools.data.some((t) => t.name === n)).map((n: string) => <Check key={n} label={n} hint="No longer available. Untick it to save." checked onChange={() => setF({ ...f, tools: toggle(f.tools, n) })} />)}
        </div>
      </fieldset>
      {!!skills.data?.length && (
        <fieldset>
          <legend className="mb-2 font-medium">Skills</legend>
          <div className="space-y-2">{skills.data.map((k) => <Check key={k.id} label={k.name} hint={k.description} checked={f.skills.includes(k.name)} onChange={() => setF({ ...f, skills: toggle(f.skills, k.name) })} />)}</div>
        </fieldset>
      )}
      <Field label="Changes to workspace files" hint="Sending anything outside always needs your approval."><select value={f.permission} onChange={(e) => setF({ ...f, permission: e.target.value })}><option value="draft">Ask me each time</option><option value="reversible_write">Allowed, with a backup of the old file</option></select></Field>
      <fieldset>
        <legend className="mb-2 font-medium">Memory it can use</legend>
        <div className="flex flex-wrap gap-x-5 gap-y-2">{Object.entries({ profile: "About you", goal: "Goals", project: "Projects", episode: "Past work", knowledge: "Knowledge", agent: "Its own notes" }).map(([k, l]) => <Check key={k} label={l} checked={f.memory_scopes.includes(k)} onChange={() => setF({ ...f, memory_scopes: toggle(f.memory_scopes, k) })} />)}</div>
      </fieldset>
      <details>
        <summary className="font-medium">Limits</summary>
        <div className="mt-3 grid gap-4 sm:grid-cols-2">
          <Field label="Model"><select value={f.model_role} onChange={(e) => setF({ ...f, model_role: e.target.value })}><option value="worker">Worker model</option><option value="planner">Planner model</option><option value="reviewer">Reviewer model</option></select></Field>
          <Field label="Most tool uses"><input type="number" min={1} max={20} value={f.max_steps} onChange={(e) => setF({ ...f, max_steps: Number(e.target.value) })} /></Field>
          <Field label="Deadline in seconds"><input type="number" min={10} max={7200} value={f.deadline_seconds} onChange={(e) => setF({ ...f, deadline_seconds: Number(e.target.value) })} /></Field>
          <Field label="Token budget"><input type="number" min={1000} max={1000000} value={f.token_budget} onChange={(e) => setF({ ...f, token_budget: Number(e.target.value) })} /></Field>
        </div>
      </details>
      <fieldset className="space-y-4 border-t border-line pt-5">
        <legend className="font-medium">Test</legend>
        <Field label="Try it with"><textarea rows={2} value={test.input} onChange={(e) => setTest({ input: e.target.value })} /></Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="The result must mention" hint="One per line"><textarea rows={2} defaultValue={test.must_contain.join("\n")} onChange={(e) => setTest({ must_contain: lines(e.target.value) })} /></Field>
          <Field label="The result must not mention" hint="One per line"><textarea rows={2} defaultValue={test.must_not_contain.join("\n")} onChange={(e) => setTest({ must_not_contain: lines(e.target.value) })} /></Field>
        </div>
      </fieldset>
      <Problem>{error}</Problem>
      <Button type="submit" tone="main" disabled={busy}>{label}</Button>
    </form>
  );
}

const BLANK = { name: "", mission: "", skills: [], tools: [], memory_scopes: ["knowledge", "agent"], permission: "draft", model_role: "worker", max_steps: 6, deadline_seconds: 600, token_budget: 40000, output_schema: { type: "object", properties: { answer: { type: "string", minLength: 1 } }, required: ["answer"], additionalProperties: false }, tests: [] };

export function Agents() {
  const { data, error } = useData<Row[]>("/agents", /^agent\./);
  const [text, setText] = useState("");
  const [spec, setSpec] = useState<Row | null>(null);
  const act = useAction();
  const go = useNavigate();
  return (
    <Page title="Agent Factory" intro="Describe an agent, check its contract, prove it works, then put it to work.">
      <Section title="New agent">
        <form
          className="space-y-3"
          onSubmit={async (e) => {
            e.preventDefault();
            const r = await act.run(() => call("POST", "/agents/draft", { text }));
            if (r) setSpec(r.spec);
          }}
        >
          <textarea required minLength={3} rows={3} aria-label="Describe the agent" value={text} onChange={(e) => setText(e.target.value)} placeholder="An agent that turns my rough meeting notes into decisions and next steps" />
          <Problem>{act.error}</Problem>
          <div className="flex flex-wrap gap-2">
            <Button type="submit" tone="main" disabled={act.busy}>{act.busy ? "Drafting…" : "Draft this agent"}</Button>
            <Button onClick={() => setSpec(BLANK)}>Start from blank</Button>
          </div>
        </form>
      </Section>
      <Section title="Your agents">
        {!data ? <Loading error={error} /> : data.length ? (
          <List>
            {data.map((a) => (
              <li key={a.id}>
                <Link to={`/agents/${a.id}`} className="flex items-center gap-4 px-4 py-3 hover:bg-wash/50">
                  <span className="min-w-0 flex-1"><span className="block font-medium">{a.name}</span><span className="line-clamp-1 text-sm text-soft">{a.spec.mission}</span></span>
                  <span className="text-sm text-soft">{a.deployed_version ? `v${a.deployed_version}` : a.versions[0].tested ? "Tested" : "Not tested"}</span>
                  <Status value={a.status} />
                </Link>
              </li>
            ))}
          </List>
        ) : <Empty>No agents yet. Deployed agents can be run by hand, on a schedule, or picked by the planner.</Empty>}
      </Section>
      {spec && <Dialog wide title="Check the draft" onClose={() => setSpec(null)}><SpecForm initial={spec} label="Save draft" submit={async (s) => { const a = await call("POST", "/agents", s); go(`/agents/${a.id}`); }} /></Dialog>}
    </Page>
  );
}

export function AgentDetail() {
  const { id } = useParams();
  const { data: a, error } = useData(`/agents/${id}`, /^(agent|run)\./);
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState("");
  const act = useAction();
  const go = useNavigate();
  if (!a) return <Loading error={error} />;
  const post = (path: string, body?: Row) => act.run(() => call("POST", `/agents/${a.id}/${path}`, body));
  const v = a.versions[0];
  const testing = v.tests[0]?.status === "running";
  const step = a.status === "retired" ? null : v.status === "draft" && !v.tested ? "test" : v.status === "draft" ? "publish" : a.deployed_version !== v.version ? "deploy" : null;
  return (
    <Page
      title={a.name}
      intro={<><Status value={a.status} /><span className="mt-2 block whitespace-pre-wrap">{a.spec.mission}</span></>}
      actions={
        <>
          {a.status !== "retired" && <Button onClick={() => setEditing(true)}>Edit</Button>}
          <Button disabled={act.busy} onClick={async () => { const c = await post("clone"); if (c) go(`/agents/${c.id}`); }}>Clone</Button>
          {a.status === "deployed" && <Button disabled={act.busy} onClick={() => post("pause")}>Pause</Button>}
          {a.status === "paused" && <Button disabled={act.busy} onClick={() => post("resume")}>Resume</Button>}
          {a.status !== "retired" && <Button tone="danger" disabled={act.busy} onClick={() => post("retire")}>Retire</Button>}
        </>
      }
    >
      <Problem>{act.error}</Problem>
      {a.status === "deployed" && (
        <Section title="Run it">
          <form className="flex flex-col gap-2 sm:flex-row" onSubmit={async (e) => { e.preventDefault(); const r = await post("run", { text }); if (r) go(`/runs/${r.id}`); }}>
            <input required aria-label="What should it work on?" value={text} onChange={(e) => setText(e.target.value)} placeholder="What should it work on?" />
            <Button type="submit" tone="main" disabled={act.busy}>Run version {a.deployed_version}</Button>
          </form>
        </Section>
      )}
      {step && (
        <Sheet className="flex flex-wrap items-center justify-between gap-3 p-4">
          <p>{step === "test" ? (v.tests[0]?.status === "failed" && v.tests[0].current ? `Version ${v.version} failed its last test. Edit it or test again.` : `Version ${v.version} must pass its test before you can publish it.`) : step === "publish" ? `Version ${v.version} passed. Publishing freezes it.` : `Version ${v.version} is published. Deploy it to put it to work.`}</p>
          <Button tone="main" disabled={act.busy || testing} onClick={() => post(`versions/${v.version}/${step}`)}>{testing ? "Testing…" : { test: "Run the test", publish: "Publish", deploy: "Deploy" }[step]}</Button>
        </Sheet>
      )}
      <Section title="Contract and access">
        <Sheet className="space-y-2 p-4">
          <p><span className="font-medium">Returns: </span>{Object.keys(a.spec.output_schema.properties).join(", ")}</p>
          <p><span className="font-medium">Tools: </span>{a.spec.tools.join(", ") || "none"}</p>
          <p><span className="font-medium">Skills: </span>{a.spec.skills.join(", ") || "none"}</p>
          <p><span className="font-medium">Limits: </span>{a.spec.max_steps} tool uses, {a.spec.deadline_seconds} seconds, {a.spec.token_budget.toLocaleString()} tokens</p>
        </Sheet>
      </Section>
      <Section title="Versions and tests">
        <div className="space-y-3">
          {a.versions.map((x: Row) => (
            <Sheet key={x.id} className="p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3>Version {x.version}{a.deployed_version === x.version ? ", in use" : ""}</h3>
                <div className="flex items-center gap-2">
                  {x.status === "published" && a.deployed_version !== x.version && x !== v && a.status !== "retired" && <Button small disabled={act.busy} onClick={() => post(`versions/${x.version}/deploy`)}>Deploy this version</Button>}
                  <Status value={x.status} />
                </div>
              </div>
              {x.tests.map((t: Row) => (
                <details key={t.id} className="mt-3 border-t border-line pt-3">
                  <summary><Status value={t.status} /> <span className="text-sm text-soft">{ago(t.created_at)}{t.model ? `, ${t.model}` : ""}{t.simulated ? ", simulated" : ""}{t.current ? "" : ", before the last edit"}</span></summary>
                  {t.results.map((r: Row, i: number) => (
                    <div key={i} className="mt-2 text-sm">
                      <p className="font-medium">{r.case}, {r.seconds} s</p>
                      <ul>{r.checks.map((c: Row, n: number) => <li key={n} className={c.ok ? "" : "text-rose"}>{c.ok ? "Passed" : "Failed"}: {c.name}{c.detail ? `. ${c.detail}` : ""}</li>)}</ul>
                      {r.output && <pre className="mt-2 max-h-60 overflow-auto rounded bg-page p-3 whitespace-pre-wrap">{JSON.stringify(r.output, null, 2)}</pre>}
                    </div>
                  ))}
                </details>
              ))}
            </Sheet>
          ))}
        </div>
      </Section>
      {a.runs.length > 0 && <Section title="Recent runs"><List>{a.runs.map((r: Row) => <li key={r.id}><Link className="flex justify-between gap-3 px-4 py-2.5 hover:bg-wash/50" to={`/runs/${r.id}`}><span className="truncate">{r.prompt}</span><Status value={r.status} /></Link></li>)}</List></Section>}
      {editing && <Dialog wide title={v.status === "published" ? `Start version ${v.version + 1}` : "Edit draft"} onClose={() => setEditing(false)}><SpecForm initial={a.spec} label="Save" submit={async (s) => { await call("PUT", `/agents/${a.id}`, s); setEditing(false); }} /></Dialog>}
    </Page>
  );
}
