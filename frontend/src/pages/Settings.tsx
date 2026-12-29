import { useEffect, useState } from "react";
import { ago, call, type Row, useAction, useData } from "../api";
import { Button, Check, Field, List, Loading, Page, Problem, Section, Sheet } from "../ui";

const PROVIDERS: Record<string, string> = { ollama: "Ollama, on this Mac", openai: "OpenAI-compatible server", anthropic: "Claude, cloud", mock: "Mock, for testing" };
const ROLES: Record<string, string> = { planner: "Planning", worker: "Doing the work", reviewer: "Checking the work" };
const gb = (n?: number) => (n ? `${(n / 1e9).toFixed(1)} GB` : "");

function Secret({ name, label, saved, onDone }: { name: string; label: string; saved: boolean; onDone: () => void }) {
  const [v, setV] = useState("");
  const { busy, error, run } = useAction();
  return (
    <form className="space-y-1" onSubmit={async (e) => { e.preventDefault(); if (await run(() => call("PUT", `/secrets/${name}`, { value: v }))) { setV(""); onDone(); } }}>
      <Field label={label}><input type="password" autoComplete="off" minLength={8} required value={v} onChange={(e) => setV(e.target.value)} placeholder={saved ? "Saved in your Keychain" : "Not set"} /></Field>
      <div className="flex gap-2"><Button small type="submit" disabled={busy || v.length < 8}>{saved ? "Replace key" : "Save key"}</Button>{saved && <Button small tone="danger" disabled={busy} onClick={async () => { await run(() => call("DELETE", `/secrets/${name}`)); onDone(); }}>Delete key</Button>}</div>
      <Problem>{error}</Problem>
    </form>
  );
}

export function SettingsPage() {
  const { data, error, reload } = useData("/settings");
  const models = useData("/models", /^(settings|model)\./);
  const [f, setF] = useState<Row | null>(null);
  const [saved, setSaved] = useState(false);
  const act = useAction();
  const bench = useAction();
  useEffect(() => {
    if (data) setF((x) => x ?? data.settings);
  }, [data]);
  if (!f || !data) return <Loading error={error} />;
  const set = (p: Row) => {
    setSaved(false);
    setF({ ...f, ...p });
  };
  const role = (r: string, p: Row) => set({ roles: { ...f.roles, [r]: { ...f.roles[r], ...p } } });
  const save = () => act.run(async () => {
    const r = await call("PUT", "/settings", f);
    setF(r.settings);
    setSaved(true);
    void models.reload();
  });
  const local: Row[] = models.data?.ollama.models ?? [];
  const used = new Set(Object.values<Row>(f.roles).map((r) => r.provider));
  const measuring = models.data?.benchmarks.some((b: Row) => b.status === "running");
  return (
    <Page title="Settings" actions={<Button tone="main" disabled={act.busy} onClick={save}>{saved ? "Saved" : "Save settings"}</Button>}>
      <Problem>{act.error}</Problem>
      <Section title="Privacy">
        <Sheet className="space-y-4 p-5">
          <Check label="Use only models on this Mac" hint="While this is on, cloud models are blocked before anything is sent, including cloud models offered through Ollama." checked={f.local_only} onChange={(v) => set({ local_only: v })} />
          <Check label="Let agents search and read the web" hint="Search words and page addresses leave this Mac. Sensitive memories are never given to agents that can use the web." checked={f.web_access} onChange={(v) => set({ web_access: v })} />
          <Check label="Share personal memories with cloud models" hint="Sensitive memories are never shared, whatever this says." disabled={f.local_only} checked={f.cloud_share_personal} onChange={(v) => set({ cloud_share_personal: v })} />
        </Sheet>
      </Section>
      <Section title="Models" note="Leave the model blank to use the first one installed in Ollama.">
        <Sheet className="space-y-5 p-5">
          {Object.entries(ROLES).map(([r, label]) => {
            const now = models.data?.roles[r];
            return (
              <div key={r}>
                <div className="grid gap-3 sm:grid-cols-2">
                  <Field label={label}><select value={f.roles[r].provider} onChange={(e) => role(r, { provider: e.target.value, model: "" })}>{Object.entries(PROVIDERS).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></Field>
                  {f.roles[r].provider === "ollama" ? (
                    <Field label="Model"><select value={f.roles[r].model} onChange={(e) => role(r, { model: e.target.value })}><option value="">First installed</option>{local.map((m) => <option key={m.name} value={m.name}>{m.name}{m.local ? "" : " (cloud)"}</option>)}{f.roles[r].model && !local.some((m) => m.name === f.roles[r].model) && <option>{f.roles[r].model}</option>}</select></Field>
                  ) : f.roles[r].provider !== "mock" && <Field label="Model"><input value={f.roles[r].model} placeholder={f.roles[r].provider === "anthropic" ? "claude-opus-5-6" : "Name on the server"} onChange={(e) => role(r, { model: e.target.value })} /></Field>}
                </div>
                {now && <p className={`mt-1 text-sm ${now.ok ? "text-soft" : "text-rose"}`}>{now.ok ? `Now using ${now.model}, ${now.local ? "on this Mac" : "in the cloud"}.` : now.problem}</p>}
              </div>
            );
          })}
          {used.has("openai") && <Field label="OpenAI-compatible address" hint="LM Studio, llama.cpp, MLX or vLLM."><input value={f.openai_url} onChange={(e) => set({ openai_url: e.target.value })} /></Field>}
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Ollama address"><input value={f.ollama_url} onChange={(e) => set({ ollama_url: e.target.value })} /></Field>
            <Field label="Context size in tokens" hint="Larger reads more at once and uses more memory. 8,192 suits an 8 GB Mac."><input type="number" min={2048} max={131072} step={1024} value={f.ollama_context} onChange={(e) => set({ ollama_context: Number(e.target.value) })} /></Field>
          </div>
        </Sheet>
      </Section>
      <Section title="Installed local models" note="Measuring runs five short skill checks and records speed and memory. Nothing is ever downloaded for you.">
        <Problem>{bench.error}</Problem>
        {!models.data ? <Loading error={models.error} /> : !models.data.ollama.running ? <Problem>Ollama is not running. Open the Ollama app or run: ollama serve</Problem> : (
          <List>
            {local.map((m) => {
              const b = models.data.benchmarks.find((x: Row) => x.model === m.name);
              return (
                <li key={m.name} className="px-4 py-3">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <span><span className="font-medium">{m.name}</span><span className="block text-sm text-soft">{[m.parameters, m.quantization, gb(m.size), m.local ? "" : "runs in the cloud"].filter(Boolean).join(", ")}</span></span>
                    <Button small disabled={bench.busy || measuring} onClick={() => bench.run(() => call("POST", "/models/measure", { model: m.name }))}>{b?.status === "running" ? "Measuring…" : "Measure"}</Button>
                  </div>
                  {b && b.status !== "running" && (
                    <details className="mt-2 text-sm">
                      <summary>{b.result.error || `${b.result.checks.filter((c: Row) => c.ok).length} of ${b.result.checks.length} checks passed, ${b.result.tokens_per_second ?? "?"} tokens a second, ${gb(b.result.memory_bytes)} memory, ${b.result.thermal}`} ({ago(b.created_at)})</summary>
                      <ul className="mt-2 space-y-1">{b.result.checks.map((c: Row) => <li key={c.name}><span className={c.ok ? "text-accent" : "text-rose"}>{c.ok ? "Passed" : "Failed"}</span>: {c.name}, {c.seconds} s<span className="block break-words text-soft">{c.detail}</span></li>)}</ul>
                    </details>
                  )}
                </li>
              );
            })}
            {!local.length && <li className="px-4 py-3">No models installed. In Terminal, run: ollama pull qwen2.5:3b</li>}
          </List>
        )}
      </Section>
      <Section title="Web search">
        <Sheet className="space-y-4 p-5">
          <Field label="Search service" hint="The built-in option needs no account but covers only Wikipedia and Hacker News links. Brave or your own SearXNG give much better business research."><select value={f.search_backend} onChange={(e) => set({ search_backend: e.target.value })}><option value="open">Built in, no account</option><option value="brave">Brave Search, needs a key</option><option value="searxng">My own SearXNG</option></select></Field>
          {f.search_backend === "searxng" && <Field label="SearXNG address" hint="JSON output must be turned on in SearXNG."><input value={f.searxng_url} onChange={(e) => set({ searxng_url: e.target.value })} /></Field>}
        </Sheet>
      </Section>
      <Section title="Keys" note="Kept in your Mac's Keychain, never in the database or logs.">
        <Sheet className="grid gap-6 p-5 md:grid-cols-3">
          <Secret name="provider:anthropic" label="Claude" saved={data.secrets["provider:anthropic"]} onDone={reload} />
          <Secret name="provider:openai" label="OpenAI-compatible server" saved={data.secrets["provider:openai"]} onDone={reload} />
          <Secret name="search:brave" label="Brave Search" saved={data.secrets["search:brave"]} onDone={reload} />
        </Sheet>
      </Section>
      <Section title="How work runs">
        <Sheet className="space-y-4 p-5">
          <Check label="Start work without showing me the plan" hint="Actions that send or change things still ask." checked={f.auto_start} onChange={(v) => set({ auto_start: v })} />
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Tasks at once" hint="Local models still answer one at a time."><input type="number" min={1} max={6} value={f.max_parallel} onChange={(e) => set({ max_parallel: Number(e.target.value) })} /></Field>
            <Field label="Most tasks in a plan"><input type="number" min={1} max={20} value={f.max_tasks} onChange={(e) => set({ max_tasks: Number(e.target.value) })} /></Field>
            <Field label="Token limit for one run"><input type="number" min={5000} value={f.run_token_budget} onChange={(e) => set({ run_token_budget: Number(e.target.value) })} /></Field>
            <Field label="Cloud cost limit for one run, in dollars"><input type="number" min={0} max={100} step="0.5" value={f.run_cost_limit_usd} onChange={(e) => set({ run_cost_limit_usd: Number(e.target.value) })} /></Field>
            <Field label="Timezone"><input value={f.timezone} onChange={(e) => set({ timezone: e.target.value })} /></Field>
            <Field label="Workspace folder" hint="The only folder agents can read or write."><input value={f.workspace_dir} onChange={(e) => set({ workspace_dir: e.target.value })} /></Field>
          </div>
        </Sheet>
      </Section>
      <p className="text-sm text-soft">Your data is in {data.data_folder}. Back it up with ./winch backup.</p>
    </Page>
  );
}
