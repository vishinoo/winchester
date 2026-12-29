import { type FormEvent, useState } from "react";
import { Link, useNavigate } from "react-router";
import { call, type Row, useAction, useData } from "../api";
import { Button, Check, Empty, List, Page, Problem, RunRow, Section } from "../ui";

const EXAMPLES = [
  "I want to build a business that can generate $1 million in annual revenue. Help me find the best path and start executing.",
  "Compare three ways to learn conversational Spanish in six months and draft a weekly routine.",
];

export function CommandBox({ goalId, projectId, autoFocus }: { goalId?: string; projectId?: string; autoFocus?: boolean }) {
  const [prompt, setPrompt] = useState("");
  const [auto, setAuto] = useState(false);
  const { busy, error, run } = useAction();
  const go = useNavigate();
  const models = useData("/models", /^settings\./);
  const planner = models.data?.roles.planner;
  const broken = planner && !planner.ok ? planner : null;
  const submit = async (e?: FormEvent) => {
    e?.preventDefault();
    if (prompt.trim().length < 3 || busy) return;
    const r = await run(() => call("POST", "/runs", { prompt: prompt.trim(), goal_id: goalId, project_id: projectId, auto_start: auto }));
    if (r) go(`/runs/${r.id}`);
  };
  return (
    <form onSubmit={submit} className="space-y-3">
      <label>
        <span className="sr-only">What do you want to happen?</span>
        <textarea
          rows={3}
          autoFocus={autoFocus}
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) void submit();
          }}
          placeholder="Describe a goal, a task or a question"
          className="text-lg"
        />
      </label>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Check label="Start without showing me the plan" checked={auto} onChange={setAuto} />
        <div className="flex items-center gap-3">
          {planner?.ok && (
            <span className="text-sm text-soft">
              {planner.provider === "mock" ? "Mock model, nothing will be real" : `${planner.model}, ${planner.local ? "on this Mac" : "cloud"}`}
            </span>
          )}
          <Button type="submit" tone="main" disabled={busy || prompt.trim().length < 3}>
            Make a plan
          </Button>
        </div>
      </div>
      {broken && (
        <Problem>
          {broken.problem} <Link to="/settings" className="underline">Open Settings</Link>
        </Problem>
      )}
      <Problem>{error}</Problem>
      {!goalId && !projectId && autoFocus && !prompt && (
        <div className="space-y-1.5">
          {EXAMPLES.map((x) => (
            <button key={x} type="button" className="block text-left text-accent hover:underline" onClick={() => setPrompt(x)}>
              {x}
            </button>
          ))}
        </div>
      )}
    </form>
  );
}

export function Command() {
  const { data } = useData<Row[]>("/runs", /^(run|task)\./);
  return (
    <Page title="Command" intro="Say what you want to be true. Winchester asks only what it must, shows you a plan, then does the work.">
      <CommandBox autoFocus />
      <Section title="Earlier requests">
        {data?.length ? <List>{data.map((r) => <RunRow key={r.id} run={r} />)}</List> : data && <Empty>Your requests will be listed here.</Empty>}
      </Section>
    </Page>
  );
}
