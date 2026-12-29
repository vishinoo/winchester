import { type FormEvent, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { call, day, type Row, today, useAction, useData } from "../api";
import { Button, Dialog, Empty, Field, List, Loading, Page, Problem, Progress, Section, Status } from "../ui";
import { CommandBox } from "./Command";
import { Documents } from "./Documents";

function ProjectForm({ project, onDone }: { project?: Row; onDone: (p: Row) => void }) {
  const goals = useData<Row[]>("/goals");
  const [f, setF] = useState<Row>({ title: "", summary: "", goal_id: "", status: "active", start_date: "", due_date: "", ...(project && Object.fromEntries(["title", "summary", "goal_id", "status", "start_date", "due_date"].map((k) => [k, project[k] ?? ""]))) });
  const { busy, error, run } = useAction();
  const set = (k: string) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  const save = async (e: FormEvent) => {
    e.preventDefault();
    const body = { ...f, goal_id: f.goal_id || null, start_date: f.start_date || null, due_date: f.due_date || null };
    const r = await run(() => call(project ? "PUT" : "POST", project ? `/projects/${project.id}` : "/projects", body));
    if (r) onDone(r);
  };
  return (
    <form onSubmit={save} className="space-y-4">
      <Field label="Project"><input required minLength={2} value={f.title} onChange={set("title")} /></Field>
      <Field label="Summary"><textarea rows={3} value={f.summary} onChange={set("summary")} /></Field>
      <Field label="Goal">
        <select value={f.goal_id} onChange={set("goal_id")}>
          <option value="">None</option>
          {goals.data?.map((g) => <option key={g.id} value={g.id}>{g.title}</option>)}
        </select>
      </Field>
      <div className="grid gap-4 sm:grid-cols-3">
        <Field label="Starts"><input type="date" value={f.start_date} onChange={set("start_date")} /></Field>
        <Field label="Due"><input type="date" value={f.due_date} onChange={set("due_date")} /></Field>
        <Field label="Status">
          <select value={f.status} onChange={set("status")}><option value="active">Active</option><option value="paused">Paused</option><option value="done">Done</option></select>
        </Field>
      </div>
      <Problem>{error}</Problem>
      <Button type="submit" tone="main" disabled={busy}>Save project</Button>
    </form>
  );
}

const seats = (items: Row[]) => items.map((i) => ({ title: i.title, status: i.status === "done" ? "done" : "pending" }));

export function Projects() {
  const { data, error } = useData<Row[]>("/projects", /^(project|item)\./);
  const [adding, setAdding] = useState(false);
  const go = useNavigate();
  if (!data) return <Loading error={error} />;
  return (
    <Page title="Projects" actions={<Button tone="main" onClick={() => setAdding(true)}>Add a project</Button>}>
      {data.length ? (
        <List>
          {data.map((p) => (
            <li key={p.id}>
              <Link to={`/projects/${p.id}`} className="flex items-center gap-4 px-4 py-3 hover:bg-wash/50">
                <Progress tasks={seats(p.items)} size={36} label={`${p.items.filter((i: Row) => i.status === "done").length} of ${p.items.length} items done`} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-medium">{p.title}</span>
                  <span className="block truncate text-sm text-soft">{p.items.filter((i: Row) => i.status === "done").length} of {p.items.length} done{p.due_date ? `. Due ${day(p.due_date)}` : ""}{p.goal_title ? `. ${p.goal_title}` : ""}</span>
                </span>
                <Status value={p.status} />
              </Link>
            </li>
          ))}
        </List>
      ) : (
        <Empty>Projects appear when a plan creates one, or you can add your own.</Empty>
      )}
      {adding && <Dialog title="Add a project" onClose={() => setAdding(false)}><ProjectForm onDone={(p) => go(`/projects/${p.id}`)} /></Dialog>}
    </Page>
  );
}

function ItemForm({ projectId, item, onDone }: { projectId: string; item?: Row; onDone: () => void }) {
  const [f, setF] = useState({ title: item?.title ?? "", detail: item?.detail ?? "", owner: item?.owner ?? "user", status: item?.status ?? "todo", due_date: item?.due_date ?? "" });
  const { busy, error, run } = useAction();
  return (
    <form
      className="space-y-4"
      onSubmit={async (e) => {
        e.preventDefault();
        if (await run(() => call(item ? "PUT" : "POST", item ? `/items/${item.id}` : `/projects/${projectId}/items`, { ...f, due_date: f.due_date || null }))) onDone();
      }}
    >
      <Field label="What needs doing?"><input required value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></Field>
      <Field label="Details"><textarea rows={3} value={f.detail} onChange={(e) => setF({ ...f, detail: e.target.value })} /></Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Who does it?" hint="Agents do not start items by themselves."><select value={f.owner} onChange={(e) => setF({ ...f, owner: e.target.value })}><option value="user">You</option><option value="agent">An agent</option></select></Field>
        <Field label="Due"><input type="date" value={f.due_date} onChange={(e) => setF({ ...f, due_date: e.target.value })} /></Field>
      </div>
      <Problem>{error}</Problem>
      <Button type="submit" tone="main" disabled={busy}>Save item</Button>
    </form>
  );
}

export function ProjectDetail() {
  const { id } = useParams();
  const { data: p, error } = useData(`/projects/${id}`, /^(project|item|artifact)\./);
  const [open, setOpen] = useState<"" | "edit" | "item" | "delete">("");
  const [item, setItem] = useState<Row | null>(null);
  const act = useAction();
  const go = useNavigate();
  if (!p) return <Loading error={error} />;
  const change = (i: Row, status: string) => act.run(() => call("PUT", `/items/${i.id}`, { title: i.title, detail: i.detail, owner: i.owner, due_date: i.due_date, status }));
  const delegate = (i: Row) => act.run(async () => {
    const r = await call("POST", "/runs", { prompt: `${i.title}. ${i.detail}`.trim(), project_id: p.id });
    go(`/runs/${r.id}`);
  });
  return (
    <Page
      title={p.title}
      intro={<>{p.summary}{p.goal_id && <span className="block pt-1">Part of <Link className="text-accent underline" to={`/goals/${p.goal_id}`}>{p.goal_title}</Link></span>}</>}
      actions={<><Button onClick={() => setOpen("edit")}>Edit</Button><Button tone="danger" onClick={() => setOpen("delete")}>Delete</Button></>}
    >
      <Section title="Work" actions={<Button small onClick={() => setOpen("item")}>Add an item</Button>}>
        <Problem>{act.error}</Problem>
        {p.items.length ? (
          <List>
            {p.items.map((i: Row) => {
              const late = i.status !== "done" && i.due_date && i.due_date < today();
              return (
                <li key={i.id} className="flex items-start gap-3 px-4 py-3">
                  <input type="checkbox" className="mt-1" aria-label={`${i.title} is done`} checked={i.status === "done"} disabled={act.busy} onChange={(e) => change(i, e.target.checked ? "done" : "todo")} />
                  <button type="button" className="min-w-0 flex-1 text-left" onClick={() => setItem(i)}>
                    <span className={i.status === "done" ? "text-soft line-through" : "font-medium"}>{i.title}</span>
                    {i.detail && <span className="block text-sm text-soft">{i.detail}</span>}
                    <span className={`block text-sm ${late ? "text-rose" : "text-soft"}`}>{i.owner === "user" ? "You" : "Agent"}{i.due_date ? `, ${late ? "was due" : "due"} ${day(i.due_date)}` : ""}</span>
                  </button>
                  {i.owner === "agent" && i.status !== "done" && <Button small onClick={() => delegate(i)} disabled={act.busy}>Plan this</Button>}
                </li>
              );
            })}
          </List>
        ) : (
          <Empty>No items yet.</Empty>
        )}
      </Section>
      <Documents items={p.artifacts} />
      <Section title="Ask for work on this project"><CommandBox projectId={p.id} goalId={p.goal_id ?? undefined} /></Section>
      {open === "edit" && <Dialog title="Edit project" onClose={() => setOpen("")}><ProjectForm project={p} onDone={() => setOpen("")} /></Dialog>}
      {open === "item" && <Dialog title="Add an item" onClose={() => setOpen("")}><ItemForm projectId={p.id} onDone={() => setOpen("")} /></Dialog>}
      {item && (
        <Dialog title="Edit item" onClose={() => setItem(null)}>
          <ItemForm projectId={p.id} item={item} onDone={() => setItem(null)} />
          <div className="mt-4 border-t border-line pt-4"><Button small tone="danger" onClick={async () => { if (await act.run(() => call("DELETE", `/items/${item.id}`))) setItem(null); }}>Remove item</Button></div>
        </Dialog>
      )}
      {open === "delete" && (
        <Dialog title="Delete this project?" onClose={() => setOpen("")}>
          <p className="mb-4">This deletes its {p.items.length} items. Documents and past runs stay.</p>
          <Button tone="danger" onClick={async () => (await act.run(() => call("DELETE", `/projects/${p.id}`))) && go("/projects")}>Delete project</Button>
        </Dialog>
      )}
    </Page>
  );
}
