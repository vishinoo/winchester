import { type FormEvent, useEffect, useState } from "react";
import { call, day, type Row, time, useAction, useData } from "../api";
import { Button, Check, Dialog, Empty, Field, List, Loading, Page, Problem } from "../ui";

const SCOPES: Record<string, string> = { profile: "About you", goal: "Goals", project: "Projects", episode: "Past work", knowledge: "Knowledge", agent: "One agent only" };
const STANDING: Record<string, string> = { confirmed: "Confirmed by you", recorded: "Recorded from work", inferred: "Unconfirmed guess" };
const SENS: Record<string, string> = { public: "Can be shared with cloud models", personal: "Cloud models only if you allow it in Settings", sensitive: "Never leaves this Mac" };

function MemoryForm({ m, all, onDone }: { m?: Row; all: Row[]; onDone: () => void }) {
  const [f, setF] = useState<Row>({ title: "", content: "", scope: "profile", scope_ref: null, sensitivity: "personal", pinned: false, ...(m && Object.fromEntries(["title", "content", "scope", "scope_ref", "sensitivity", "pinned"].map((k) => [k, m[k]]))) });
  const [other, setOther] = useState("");
  const agents = useData<Row[]>("/agents");
  const history = useData<Row[]>(m ? `/memory/${m.id}/history` : null);
  const { busy, error, run } = useAction();
  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (await run(() => call(m ? "PUT" : "POST", m ? `/memory/${m.id}` : "/memory", f))) onDone();
  };
  const then = async (fn: () => Promise<unknown>) => (await run(fn)) && onDone();
  return (
    <>
      <form onSubmit={save} className="space-y-4">
        <Field label="Title"><input required value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></Field>
        <Field label="What to remember"><textarea required rows={4} value={f.content} onChange={(e) => setF({ ...f, content: e.target.value })} /></Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Kind"><select value={f.scope} onChange={(e) => setF({ ...f, scope: e.target.value, scope_ref: null })}>{Object.entries(SCOPES).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></Field>
          <Field label="Privacy" hint={SENS[f.sensitivity]}><select value={f.sensitivity} onChange={(e) => setF({ ...f, sensitivity: e.target.value })}><option value="public">Not private</option><option value="personal">Personal</option><option value="sensitive">Sensitive</option></select></Field>
        </div>
        {f.scope === "agent" && <Field label="Agent"><select required value={f.scope_ref ?? ""} onChange={(e) => setF({ ...f, scope_ref: e.target.value })}><option value="">Choose</option>{agents.data?.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select></Field>}
        <Check label="Always include this" hint="Pinned memories are considered for every task." checked={f.pinned} onChange={(v) => setF({ ...f, pinned: v })} />
        <Problem>{error}</Problem>
        <div className="flex flex-wrap gap-2">
          <Button type="submit" tone="main" disabled={busy}>Save memory</Button>
          {m && m.standing !== "confirmed" && <Button disabled={busy} onClick={() => then(() => call("POST", `/memory/${m.id}/confirm`))}>Confirm it is true</Button>}
          {m && <Button tone="danger" disabled={busy} onClick={() => then(() => call("DELETE", `/memory/${m.id}`))}>Delete for good</Button>}
        </div>
      </form>
      {m && (
        <div className="mt-6 space-y-4 border-t border-line pt-4 text-sm">
          <p className="text-soft">{STANDING[m.standing]}. Source: {m.source}. Confidence {Math.round(m.confidence * 100)}%. Version {m.version}, changed {day(m.updated_at)}.</p>
          {all.length > 1 && (
            <div className="flex items-end gap-2">
              <Field label="Merge another memory into this one"><select value={other} onChange={(e) => setOther(e.target.value)}><option value="">Choose</option>{all.filter((x) => x.id !== m.id).map((x) => <option key={x.id} value={x.id}>{x.title}</option>)}</select></Field>
              <Button disabled={!other || busy} onClick={() => then(() => call("POST", `/memory/${m.id}/merge`, { other_id: other }))}>Merge</Button>
            </div>
          )}
          {!!history.data?.length && (
            <details><summary className="font-medium">Earlier versions ({history.data.length})</summary><ul className="mt-2 space-y-2">{history.data.map((v) => <li key={v.id} className="rounded bg-sheet px-3 py-2"><span className="text-soft">{time(v.created_at)}</span><br />{v.snapshot.content}</li>)}</ul></details>
          )}
        </div>
      )}
    </>
  );
}

export function Memory() {
  const [q, setQ] = useState("");
  const [typed, setTyped] = useState("");
  const [scope, setScope] = useState("");
  const { data, error, reload } = useData<Row[]>(`/memory?q=${encodeURIComponent(q)}&scope=${scope}`, /^memory\./);
  const [open, setOpen] = useState<Row | true | null>(null);
  const act = useAction();
  useEffect(() => {
    const t = setTimeout(() => setQ(typed), 200);
    return () => clearTimeout(t);
  }, [typed]);
  const exportAll = () => act.run(async () => {
    const d = await call("GET", "/memory/export");
    const url = URL.createObjectURL(new Blob([JSON.stringify(d, null, 2)], { type: "application/json" }));
    Object.assign(document.createElement("a"), { href: url, download: "winchester-memory.json" }).click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  const done = () => {
    setOpen(null);
    void reload();
  };
  return (
    <Page title="Memory" intro="Stored only on this Mac. Guesses stay marked as guesses until you confirm them." actions={<><Button tone="main" onClick={() => setOpen(true)}>Add a memory</Button><Button onClick={exportAll}>Export all</Button></>}>
      <div className="flex flex-col gap-3 sm:flex-row">
        <input type="search" aria-label="Search memory" placeholder="Search memory" value={typed} onChange={(e) => setTyped(e.target.value)} />
        <select aria-label="Kind" className="sm:max-w-52" value={scope} onChange={(e) => setScope(e.target.value)}><option value="">All kinds</option>{Object.entries(SCOPES).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
      </div>
      <Problem>{act.error || error}</Problem>
      {!data ? <Loading /> : data.length ? (
        <List>
          {data.map((m) => (
            <li key={m.id}>
              <button type="button" className="block w-full px-4 py-3 text-left hover:bg-wash/50" onClick={() => setOpen(m)}>
                <span className="flex flex-wrap items-baseline justify-between gap-x-3"><span className="font-medium">{m.title}</span><span className={`text-sm ${m.standing === "inferred" ? "text-amber" : "text-soft"}`}>{STANDING[m.standing]}</span></span>
                <span className="line-clamp-2 text-soft">{m.content}</span>
                <span className="text-sm text-soft">{SCOPES[m.scope]}{m.pinned ? ", pinned" : ""}{m.sensitivity === "sensitive" ? ", sensitive" : ""}</span>
              </button>
            </li>
          ))}
        </List>
      ) : <Empty>{q || scope ? "Nothing matches." : "Nothing remembered yet. Tell Winchester about your skills, limits and preferences to get better plans."}</Empty>}
      {open && <Dialog title={open === true ? "Add a memory" : "Memory"} onClose={() => setOpen(null)}><MemoryForm m={open === true ? undefined : open} all={data ?? []} onDone={done} /></Dialog>}
    </Page>
  );
}
