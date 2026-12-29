import { type FormEvent, useMemo, useState } from "react";
import { Link, useParams } from "react-router";
import { ago, call, lasted, type Row, useAction, useData } from "../api";
import { Button, Dialog, Empty, Field, List, Loading, Markdown, Page, Problem, Section, Sheet, Status, Tier } from "../ui";
import { ApprovalCard } from "./Approvals";
import { Documents } from "./Documents";
import { Graph } from "./Graph";

function Questions({ run }: { run: Row }) {
  const [a, setA] = useState<Record<string, string>>(Object.fromEntries(run.questions.map((q: Row) => [q.id, q.suggested])));
  const act = useAction();
  return (
    <Sheet className="space-y-5 p-5">
      <p>
        Winchester understood: <strong>{run.intent.outcome}</strong>
      </p>
      {run.questions.map((q: Row) => (
        <fieldset key={q.id}>
          <legend className="mb-2 font-medium">{q.question}</legend>
          {q.options.length > 0 && (
            <div className="mb-2 flex flex-wrap gap-2">
              {q.options.map((o: string) => (
                <label key={o} className={`cursor-pointer rounded-md border px-3 py-1.5 ${a[q.id] === o ? "border-accent bg-wash" : "border-line"}`}>
                  <input type="radio" name={q.id} className="mr-2 inline-block align-middle" checked={a[q.id] === o} onChange={() => setA({ ...a, [q.id]: o })} />
                  {o}
                </label>
              ))}
            </div>
          )}
          <input aria-label={q.question} value={a[q.id]} onChange={(e) => setA({ ...a, [q.id]: e.target.value })} placeholder={q.options.length ? "Or type your own" : "For example: I can code, 10 hours a week, $2,000 to risk"} />
        </fieldset>
      ))}
      <Problem>{act.error}</Problem>
      <Button tone="main" disabled={act.busy} onClick={() => act.run(() => call("POST", `/runs/${run.id}/answers`, { answers: a }))}>Continue to the plan</Button>
    </Sheet>
  );
}

function TaskPanel({ t, run, sources }: { t: Row; run: Row; sources: Record<string, Row> }) {
  const [text, setText] = useState("");
  const act = useAction();
  const m = t.context_manifest;
  const steps = t.transcript.filter((e: Row) => e.type !== "finish");
  const open = !run.final && !["done", "failed", "blocked", "cancelled"].includes(t.status);
  return (
    <Sheet className="p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2>{t.title}</h2>
        <Status value={t.status} />
      </div>
      {t.error && <div className="mt-2"><Problem>{t.error}</Problem></div>}
      {t.rendered ? <div className="mt-3"><Markdown text={t.rendered.replace(/^# .*\n/, "")} sources={sources} /></div> : <p className="mt-2 max-w-prose whitespace-pre-wrap text-soft">{t.mission}</p>}
      {steps.length > 0 && (
        <details className="mt-4" open={t.status === "running"}>
          <summary className="font-medium">Steps taken ({steps.length})</summary>
          <ol className="mt-2 space-y-2">
            {steps.map((e: Row, i: number) => (
              <li key={i} className="rounded-md bg-page px-3 py-2 text-sm">
                {e.type === "user" ? <>You said: {e.text}</> : (
                  <>
                    <span className="font-medium">{e.tool}</span> <span className="break-all text-soft">{Object.values(e.args).map((v) => (typeof v === "string" ? v : JSON.stringify(v))).join(", ").slice(0, 200)}</span>
                    {!e.ok && <span className="block text-rose">{e.result?.error}</span>}
                  </>
                )}
              </li>
            ))}
          </ol>
        </details>
      )}
      <details className="mt-3">
        <summary className="font-medium">What the model saw</summary>
        <div className="mt-2 space-y-1 text-sm text-soft">
          {m.model ? <p>{m.model}, {m.model_is_local ? "on this Mac" : "in the cloud"}. {t.tokens_used.toLocaleString()} tokens.</p> : <p>{t.model_used || "Not started yet."}</p>}
          {m.used?.length > 0 && <p>Memories used: {m.used.map((x: Row) => x.title).join(", ")}</p>}
          {m.withheld?.length > 0 && <p>{m.withheld.length} memories held back: {m.withheld[0].reason}</p>}
          <p>Tools given: {t.tools.join(", ") || "none"}</p>
          {t.tainted && <p>This agent read outside content, so any change it wants to make needs your approval.</p>}
        </div>
      </details>
      {open && run.status !== "planned" && (
        <form
          className="mt-4 flex gap-2"
          onSubmit={async (e) => {
            e.preventDefault();
            if (await act.run(() => call("POST", `/runs/${run.id}/messages`, { text, task_key: t.key }))) setText("");
          }}
        >
          <input required aria-label={`Message to ${t.title}`} value={text} onChange={(e) => setText(e.target.value)} placeholder="Tell this agent something" />
          <Button type="submit" disabled={act.busy}>Send</Button>
        </form>
      )}
      <Problem>{act.error}</Problem>
      {run.messages.filter((x: Row) => !x.task_key || x.task_key === t.key).map((x: Row) => (
        <p key={x.id} className="mt-2 text-sm text-soft">You: {x.content} ({x.delivered_to.includes(t.key) ? "read" : "read at its next step"})</p>
      ))}
    </Sheet>
  );
}

export function RunView({ id, compact }: { id: string; compact?: boolean }) {
  const { data: r, error } = useData(`/runs/${id}`, (e) => e.run_id === id);
  const [picked, setPicked] = useState("");
  const [changing, setChanging] = useState(false);
  const [feedback, setFeedback] = useState("");
  const act = useAction();
  const sources = useMemo<Record<string, Row>>(() => Object.fromEntries((r?.evidence ?? []).map((e: Row) => [e.ref, e])), [r]);
  if (!r) return <Loading error={error} />;
  const does = (a: string) => act.run(() => call("POST", `/runs/${r.id}/${a}`));
  const pending = r.approvals.filter((a: Row) => a.status === "pending");
  const selected = r.tasks.find((t: Row) => t.key === picked) ?? r.tasks.find((t: Row) => t.status === "running") ?? r.tasks.find((t: Row) => t.status === "failed");
  const stop = <Button tone="danger" disabled={act.busy} onClick={() => does("cancel")}>Cancel</Button>;
  const actions: Record<string, React.ReactNode> = {
    planning: stop, needs_input: stop, verifying: stop,
    planned: <><Button tone="main" disabled={act.busy} onClick={() => does("start")}>Start the work</Button><Button onClick={() => setChanging(true)}>Change the plan</Button>{stop}</>,
    running: <><Button disabled={act.busy} onClick={() => does("pause")}>Pause</Button>{stop}</>,
    waiting_approval: <><Button disabled={act.busy} onClick={() => does("pause")}>Pause</Button>{stop}</>,
    paused: <><Button tone="main" disabled={act.busy} onClick={() => does("resume")}>Resume</Button>{stop}</>,
    needs_review: <><Button tone="main" disabled={act.busy} onClick={() => does("accept")}>Accept the result</Button>{r.tasks.some((t: Row) => ["failed", "blocked"].includes(t.status)) && <Button disabled={act.busy} onClick={() => does("retry")}>Retry what failed</Button>}</>,
    failed: <Button tone="main" disabled={act.busy} onClick={() => does("retry")}>Try again</Button>,
  };
  const replan = async (e: FormEvent) => {
    e.preventDefault();
    if (await act.run(() => call("POST", `/runs/${r.id}/replan`, { text: feedback }))) {
      setChanging(false);
      setFeedback("");
      setPicked("");
    }
  };
  const body = (
    <>
      {r.simulated && <p className="rounded-md bg-amber-wash px-4 py-2.5 text-amber">This run uses the mock model. Nothing in it is real.</p>}
      <Problem>{act.error}</Problem>
      {r.status === "needs_input" && <Questions run={r} />}
      {pending.map((a: Row) => <ApprovalCard key={a.id} a={a} />)}
      {r.report && (
        <Section title="Result">
          <Sheet className="p-5">
            <Markdown text={r.report} sources={sources} />
            {r.verification.checks && (
              <details className="mt-4 border-t border-line pt-3">
                <summary className="font-medium">How it was checked</summary>
                <ul className="mt-2 space-y-1.5 text-sm">
                  {r.verification.checks.map((c: Row) => <li key={c.name}><span className={c.ok ? "text-accent" : "text-rose"}>{c.ok ? "Passed" : "Look here"}</span>: {c.name}{c.detail ? `. ${c.detail}` : ""}</li>)}
                </ul>
              </details>
            )}
          </Sheet>
        </Section>
      )}
      {r.tasks.length > 0 && (
        <Section title={r.kind === "command" ? "Plan" : "Task"} note={r.plan.summary}>
          {r.plan.origin && (
            <p className="mb-3 text-sm text-soft">
              {r.plan.origin}.{r.plan.repairs?.length > 0 && ` Corrected by Winchester: ${r.plan.repairs.join("; ")}.`}
            </p>
          )}
          {r.tasks.length > 1 && <Graph tasks={r.tasks} selected={selected?.key} onSelect={setPicked} height={compact ? 460 : 380} />}
          <div className="mt-4">
            {selected || r.tasks.length === 1 ? <TaskPanel key={(selected ?? r.tasks[0]).id} t={selected ?? r.tasks[0]} run={r} sources={sources} /> : <p className="text-soft">Choose a task to see its mission and result.</p>}
          </div>
        </Section>
      )}
      <Documents items={r.artifacts} sources={sources} />
      {r.evidence.length > 0 && (
        <Section title="Sources" note="Every page this work found. Only opened pages were read in full.">
          <List>
            {r.evidence.map((e: Row) => (
              <li key={e.id} className="flex gap-3 px-4 py-2.5">
                <span className="w-8 shrink-0 text-soft">{e.ref}</span>
                <span className="min-w-0 flex-1">
                  {/^https?:/.test(e.url) ? <a className="break-words text-accent underline" href={e.url} target="_blank" rel="noreferrer noopener">{e.title || e.url}</a> : e.title}
                  <span className="block truncate text-sm text-soft">{e.url}</span>
                </span>
                <span className="text-sm whitespace-nowrap text-soft">{e.fetched ? "Opened" : "Snippet only"}</span>
              </li>
            ))}
          </List>
        </Section>
      )}
      {r.tool_calls.length > 0 && (
        <details>
          <summary className="text-lg font-semibold">Every tool call ({r.tool_calls.length})</summary>
          <div className="mt-3">
            <List>
              {r.tool_calls.map((c: Row) => (
                <li key={c.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 py-2 text-sm">
                  <span className="font-medium">{c.tool}</span><Tier value={c.tier} />
                  <span className="min-w-0 flex-1 truncate text-soft">{c.readback || c.result?.error || c.reason}</span>
                  <span className={c.status === "ok" ? "text-soft" : "text-rose"}>{{ ok: "Done", error: "Failed", unknown: "Outcome unknown", blocked: "Blocked", started: "Running" }[c.status as string]}</span>
                </li>
              ))}
            </List>
          </div>
        </details>
      )}
      {!r.tasks.length && r.status === "planning" && <Empty>Reading your request and planning. A small local model takes a few seconds, longer the first time it loads.</Empty>}
      {changing && (
        <Dialog title="Change the plan" onClose={() => setChanging(false)}>
          <form onSubmit={replan} className="space-y-4">
            <Field label="What should be different?"><textarea required rows={3} value={feedback} onChange={(e) => setFeedback(e.target.value)} /></Field>
            <Problem>{act.error}</Problem>
            <Button type="submit" tone="main" disabled={act.busy}>Make a new plan</Button>
          </form>
        </Dialog>
      )}
    </>
  );
  if (compact)
    return (
      <div className="space-y-7">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3"><Status value={r.status} /><Link className="text-accent underline" to={`/runs/${r.id}`}>Open full run</Link></div>
          <div className="flex gap-2">{actions[r.status]}</div>
        </div>
        {body}
      </div>
    );
  const cost = r.cost_usd === null ? "unknown cost" : r.cost_usd ? `$${r.cost_usd.toFixed(3)}` : "no model cost";
  return (
    <Page
      title={r.title}
      intro={
        <>
          <span className="flex flex-wrap items-center gap-2"><Status value={r.status} /> {r.status_detail}</span>
          {r.prompt !== r.title && <span className="mt-2 block break-words">You asked: {r.prompt}</span>}
          <span className="mt-1 block text-sm">
            {ago(r.created_at)}{r.started_at ? `. ${r.finished_at ? "Took" : "Running for"} ${lasted(r.started_at, r.finished_at)}` : ""}. {(r.input_tokens + r.output_tokens).toLocaleString()} tokens, {cost}.{" "}
            {r.goal_id && <Link className="text-accent underline" to={`/goals/${r.goal_id}`}>See the goal</Link>}
          </span>
        </>
      }
      actions={actions[r.status]}
    >
      {body}
    </Page>
  );
}

export const RunDetail = () => <RunView id={useParams().id!} />;
