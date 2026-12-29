import { type FormEvent, useState } from "react";
import { Link } from "react-router";
import { call, day, type Row, useAction, useData } from "../api";
import { Button, Dialog, Empty, Field, List, Loading, Page, Problem, Section, Tier } from "../ui";

function SkillForm({ k, onDone }: { k?: Row; onDone: () => void }) {
  const [f, setF] = useState({ name: k?.name ?? "", description: k?.description ?? "", instructions: k?.instructions ?? "" });
  const { busy, error, run } = useAction();
  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (await run(() => call(k ? "PUT" : "POST", k ? `/skills/${k.id}` : "/skills", f))) onDone();
  };
  return (
    <form onSubmit={save} className="space-y-4">
      <Field label="Name"><input required minLength={2} disabled={!!k} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
      <Field label="When to use it"><input value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field>
      <Field label="Instructions" hint="Skills guide an agent. They cannot give it tools or permissions."><textarea required minLength={5} rows={10} value={f.instructions} onChange={(e) => setF({ ...f, instructions: e.target.value })} /></Field>
      <Problem>{error}</Problem>
      <div className="flex gap-2">
        <Button type="submit" tone="main" disabled={busy}>Save skill</Button>
        {k && <Button tone="danger" disabled={busy} onClick={async () => (await run(() => call("DELETE", `/skills/${k.id}`))) && onDone()}>Delete</Button>}
      </div>
    </form>
  );
}

function PreauthForm({ tools, onDone }: { tools: Row[]; onDone: () => void }) {
  const [tool, setTool] = useState(tools[0].name);
  const [match, setMatch] = useState<Record<string, string>>({});
  const [uses, setUses] = useState("1");
  const [hours, setHours] = useState("24");
  const { busy, error, run } = useAction();
  const inputs = Object.keys(tools.find((t) => t.name === tool)?.schema.properties ?? {});
  return (
    <form className="space-y-4" onSubmit={async (e) => { e.preventDefault(); const m = Object.fromEntries(Object.entries(match).filter(([, v]) => v)); if (await run(() => call("POST", "/preauthorizations", { tool, match: m, uses: Number(uses), hours: Number(hours) }))) onDone(); }}>
      <p className="text-soft">Lets one exact action run without asking. It does not apply to agents that have read outside content.</p>
      <Field label="Tool"><select value={tool} onChange={(e) => { setTool(e.target.value); setMatch({}); }}>{tools.map((t) => <option key={t.name}>{t.name}</option>)}</select></Field>
      {inputs.map((k) => <Field key={k} label={`${k} must be exactly`}><input value={match[k] ?? ""} onChange={(e) => setMatch({ ...match, [k]: e.target.value })} /></Field>)}
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Times"><input type="number" min={1} max={20} value={uses} onChange={(e) => setUses(e.target.value)} /></Field>
        <Field label="Expires after hours"><input type="number" min={1} max={720} value={hours} onChange={(e) => setHours(e.target.value)} /></Field>
      </div>
      <Problem>{error || (!inputs.length && "This tool does not describe its inputs, so it cannot be preauthorized.")}</Problem>
      <Button type="submit" tone="main" disabled={busy || !inputs.length}>Preauthorize</Button>
    </form>
  );
}

export function Tools() {
  const skills = useData<Row[]>("/skills", /^skill\./);
  const tools = useData<Row[]>("/tools", /^connector\./);
  const pre = useData<Row[]>("/preauthorizations", /^(approval|tool)\./);
  const [skill, setSkill] = useState<Row | true | null>(null);
  const [adding, setAdding] = useState(false);
  const act = useAction();
  if (!tools.data || !skills.data) return <Loading error={tools.error || skills.error} />;
  const external = tools.data.filter((t) => t.tier === "external");
  return (
    <Page title="Skills & Tools" intro="Skills are reusable instructions. Tools are the only ways an agent can act, and each one has a fixed risk level.">
      <Section title="Skills" actions={<Button small onClick={() => setSkill(true)}>Add a skill</Button>}>
        {skills.data.length ? <List>{skills.data.map((k) => <li key={k.id}><button type="button" className="block w-full px-4 py-3 text-left hover:bg-wash/50" onClick={() => setSkill(k)}><span className="font-medium">{k.name}</span><span className="block text-sm text-soft">{k.description}</span></button></li>)}</List> : <Empty>No skills yet. Write one for anything you explain more than once, such as your tone of voice.</Empty>}
      </Section>
      <Section title="Tools">
        <List>
          {tools.data.map((t) => (
            <li key={t.name} className="flex flex-wrap items-center gap-x-4 gap-y-1 px-4 py-3">
              <span className="min-w-0 flex-1 basis-72"><span className="font-medium">{t.name}</span><span className="block text-sm text-soft">{t.description}</span></span>
              {t.egress && <span className="text-sm text-soft">Uses the network</span>}
              <Tier value={t.tier} />
            </li>
          ))}
        </List>
        <p className="mt-2 text-sm text-soft">Add more in <Link className="text-accent underline" to="/integrations">Integrations</Link>.</p>
      </Section>
      {external.length > 0 && (
        <Section title="Preauthorized actions" actions={<Button small onClick={() => setAdding(true)}>Preauthorize an action</Button>}>
          <Problem>{act.error}</Problem>
          {pre.data?.length ? <List>{pre.data.map((p) => <li key={p.id} className="flex items-center gap-3 px-4 py-3"><span className="min-w-0 flex-1"><span className="font-medium">{p.tool}</span><span className="block text-sm break-words text-soft">{Object.entries(p.match).map(([k, v]) => `${k} is “${v}”`).join(", ")}. {p.uses_left} left, until {day(p.expires_at)}.</span></span><Button small tone="danger" onClick={async () => { await act.run(() => call("DELETE", `/preauthorizations/${p.id}`)); void pre.reload(); }}>Revoke</Button></li>)}</List> : <Empty>None. Every external action asks first.</Empty>}
        </Section>
      )}
      {skill && <Dialog title={skill === true ? "Add a skill" : skill.name} onClose={() => setSkill(null)}><SkillForm k={skill === true ? undefined : skill} onDone={() => { setSkill(null); void skills.reload(); }} /></Dialog>}
      {adding && <Dialog title="Preauthorize an action" onClose={() => setAdding(false)}><PreauthForm tools={external} onDone={() => { setAdding(false); void pre.reload(); }} /></Dialog>}
    </Page>
  );
}
