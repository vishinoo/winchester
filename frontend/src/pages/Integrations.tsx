import { type FormEvent, useState } from "react";
import { ago, call, type Row, useAction, useData } from "../api";
import { Button, Dialog, Empty, Field, Loading, Page, Problem, Sheet, Status } from "../ui";

const KINDS: Record<string, { label: string; about: string }> = {
  mcp_stdio: { label: "MCP server on this Mac", about: "Winchester starts the command when a tool is needed. The command runs with your user account, so only add software you trust." },
  mcp_http: { label: "MCP server over the network", about: "Connects to an MCP address you already run or subscribe to." },
  openclaw: { label: "OpenClaw gateway", about: "Uses the gateway's tools/invoke API. Its token is an owner credential, so Winchester's own rules stay in charge of every call." },
  webhook: { label: "Webhook", about: "Sends a short message to Slack, Discord, n8n or anything that accepts one. Every message asks you first." },
};
const START: Row = { kind: "mcp_stdio", name: "", command: "", url: "", secret_env: "", field: "text", secret: "" };
const BROWSER = { ...START, name: "browser", command: "npx -y @playwright/mcp@latest --isolated" };

function ConnectorForm({ initial, onDone }: { initial: Row; onDone: () => void }) {
  const [f, setF] = useState<Row>(initial);
  const { busy, error, run } = useAction();
  const set = (k: string) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (await run(() => call("POST", "/connectors", f))) onDone();
  };
  return (
    <form onSubmit={save} className="space-y-4">
      <Field label="Type" hint={KINDS[f.kind].about}><select value={f.kind} onChange={(e) => setF({ ...START, name: f.name, kind: e.target.value, url: e.target.value === "openclaw" ? "http://127.0.0.1:18789" : "" })}>{Object.entries(KINDS).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}</select></Field>
      <Field label="Short name" hint="Lowercase letters, numbers and dashes. Tools are listed under it."><input required pattern="[a-z][a-z0-9\-]{1,30}" value={f.name} onChange={set("name")} /></Field>
      {f.kind === "mcp_stdio" ? (
        <>
          <Field label="Command"><input required value={f.command} onChange={set("command")} placeholder="npx -y some-mcp-server" /></Field>
          <Field label="Secret variable name" hint="Only if the server needs a key, for example API_KEY."><input pattern="[A-Z_][A-Z0-9_]*" value={f.secret_env} onChange={set("secret_env")} /></Field>
          {f.secret_env && <Field label="Secret"><input type="password" autoComplete="off" value={f.secret} onChange={set("secret")} /></Field>}
        </>
      ) : (
        <>
          <Field label="Address" hint={f.kind === "webhook" ? "Kept in your Keychain, because the address itself is a password." : undefined}><input required type="url" value={f.url} onChange={set("url")} /></Field>
          {f.kind === "webhook" ? <Field label="Message field" hint="Slack uses text. Discord uses content."><input required value={f.field} onChange={set("field")} /></Field> : <Field label="Token" hint="Kept in your Keychain."><input type="password" autoComplete="off" value={f.secret} onChange={set("secret")} /></Field>}
        </>
      )}
      <Problem>{error}</Problem>
      <Button type="submit" tone="main" disabled={busy}>{busy ? "Connecting…" : "Connect"}</Button>
    </form>
  );
}

function ConnectorCard({ c }: { c: Row }) {
  const act = useAction();
  const [name, setName] = useState("");
  const [gone, setGone] = useState(false);
  const setTool = (t: Row, p: Row) => act.run(() => call("PUT", `/connectors/${c.id}/tools`, { name: t.name, enabled: t.enabled ?? true, tier: t.tier ?? "external", ...p }));
  return (
    <Sheet className="p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2>{c.name}</h2>
          <p className="text-sm break-all text-soft">{KINDS[c.kind].label}{c.config.command || c.config.url ? `: ${c.config.command || c.config.url}` : ""}</p>
          <p className={`mt-1 text-sm ${c.health === "error" ? "text-rose" : "text-soft"}`}>{c.health_detail}{c.checked_at ? ` Checked ${ago(c.checked_at)}.` : ""}</p>
        </div>
        <Status value={c.enabled ? c.health : "paused"} />
      </div>
      <div className="mt-3 flex flex-wrap gap-2">
        <Button small disabled={act.busy} onClick={() => act.run(() => call("POST", `/connectors/${c.id}/check`))}>{act.busy ? "Checking…" : "Check now"}</Button>
        <Button small disabled={act.busy} onClick={() => act.run(() => call("POST", `/connectors/${c.id}/${c.enabled ? "disable" : "enable"}`))}>{c.enabled ? "Turn off" : "Turn on"}</Button>
        <Button small tone="danger" onClick={() => setGone(true)}>Remove</Button>
      </div>
      <Problem>{act.error}</Problem>
      {c.tools.length > 0 && c.kind !== "webhook" && (
        <ul className="mt-4 divide-y divide-line border-t border-line">
          {c.tools.map((t: Row) => (
            <li key={t.name} className="flex flex-wrap items-center gap-3 py-2.5">
              <input type="checkbox" aria-label={`Allow ${t.name}`} checked={!!t.enabled} disabled={act.busy} onChange={(e) => setTool(t, { enabled: e.target.checked })} />
              <span className="min-w-0 flex-1 basis-60"><span className="font-medium">{t.name}</span><span className="line-clamp-2 text-sm text-soft">{t.description}</span></span>
              <select aria-label={`Risk level of ${t.name}`} className="w-auto text-sm" value={t.tier} disabled={act.busy} onChange={(e) => setTool(t, { tier: e.target.value })}>
                <option value="external">Ask every time</option><option value="reversible_write">Reversible change</option><option value="draft">Only drafts</option><option value="read">Only reads</option>
              </select>
            </li>
          ))}
        </ul>
      )}
      {c.kind === "openclaw" && (
        <form className="mt-4 flex gap-2" onSubmit={async (e) => { e.preventDefault(); if (await setTool({ name }, {})) setName(""); }}>
          <input required aria-label="OpenClaw tool name" value={name} onChange={(e) => setName(e.target.value)} placeholder="OpenClaw tool name, such as sessions_list" />
          <Button type="submit" disabled={act.busy}>Allow tool</Button>
        </form>
      )}
      {gone && <Dialog title={`Remove ${c.name}?`} onClose={() => setGone(false)}><p className="mb-4">Agents that use its tools will stop being able to. Its secret is deleted from your Keychain.</p><Button tone="danger" onClick={() => act.run(() => call("DELETE", `/connectors/${c.id}`))}>Remove connector</Button></Dialog>}
    </Sheet>
  );
}

export function Integrations() {
  const { data, error } = useData<Row[]>("/connectors", /^connector\./);
  const [form, setForm] = useState<Row | null>(null);
  if (!data) return <Loading error={error} />;
  return (
    <Page title="Integrations" intro="New tools start switched off and set to ask every time. If a server changes a tool later, it switches off again until you look at it." actions={<Button tone="main" onClick={() => setForm(START)}>Add a connector</Button>}>
      {data.length ? <div className="space-y-4">{data.map((c) => <ConnectorCard key={c.id} c={c} />)}</div> : <Empty>Nothing connected. Winchester already has web search, page reading, files in one workspace folder, memory and a calculator.</Empty>}
      {!data.some((c) => c.name === "browser") && (
        <Sheet className="flex flex-wrap items-center justify-between gap-3 p-4">
          <p className="max-w-xl">Some pages only work in a real browser. Microsoft's Playwright server adds one. The first use downloads it from npm.</p>
          <Button onClick={() => setForm(BROWSER)}>Set up a browser</Button>
        </Sheet>
      )}
      {form && <Dialog title="Add a connector" onClose={() => setForm(null)}><ConnectorForm initial={form} onDone={() => setForm(null)} /></Dialog>}
    </Page>
  );
}
