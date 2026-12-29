import { X } from "lucide-react";
import { type ButtonHTMLAttributes, type ReactNode, useEffect, useId, useRef } from "react";
import { Link } from "react-router";
import type { Row } from "./api";

const cx = (...c: (string | false | undefined)[]) => c.filter(Boolean).join(" ");

type Tone = "main" | "plain" | "quiet" | "danger";
export const buttonClass = (tone: Tone = "plain", small = false) =>
  cx(
    "inline-flex items-center justify-center gap-2 rounded-md font-medium whitespace-nowrap transition-colors disabled:opacity-50",
    small ? "px-2.5 py-1 text-sm" : "px-4 py-2",
    tone === "main" && "bg-fill text-white hover:brightness-110",
    tone === "plain" && "border border-line bg-sheet hover:bg-wash",
    tone === "quiet" && "text-accent hover:bg-wash",
    tone === "danger" && "border border-line bg-sheet text-rose hover:bg-rose-wash",
  );

export function Button({ tone, small, className, ...p }: ButtonHTMLAttributes<HTMLButtonElement> & { tone?: Tone; small?: boolean }) {
  return <button type="button" {...p} className={cx(buttonClass(tone, small), className)} />;
}

export function Page({ title, intro, actions, children }: { title: string; intro?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  useEffect(() => {
    document.title = `${title}, Winchester`;
  }, [title]);
  return (
    <div className="mx-auto max-w-5xl px-5 py-8 md:px-10">
      <header className="mb-7 flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0 max-w-2xl">
          <h1>{title}</h1>
          {intro && <div className="mt-1.5 text-soft">{intro}</div>}
        </div>
        {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
      </header>
      <div className="space-y-9">{children}</div>
    </div>
  );
}

export function Section({ title, note, actions, children }: { title: string; note?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return (
    <section>
      <div className="mb-3 flex flex-wrap items-end justify-between gap-2">
        <div>
          <h2>{title}</h2>
          {note && <p className="text-sm text-soft">{note}</p>}
        </div>
        {actions}
      </div>
      {children}
    </section>
  );
}

export const Sheet = ({ children, className }: { children: ReactNode; className?: string }) => (
  <div className={cx("rounded-lg border border-line bg-sheet", className)}>{children}</div>
);
export const List = ({ children }: { children: ReactNode }) => <ul className="divide-y divide-line rounded-lg border border-line bg-sheet">{children}</ul>;

export function Empty({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return (
    <div className="rounded-lg border border-dashed border-line px-5 py-6 text-soft">
      <p className="max-w-prose">{children}</p>
      {action && <div className="mt-3">{action}</div>}
    </div>
  );
}

export const Problem = ({ children }: { children?: ReactNode }) =>
  children ? (
    <p role="alert" className="rounded-md bg-rose-wash px-3 py-2 text-sm text-rose">
      {children}
    </p>
  ) : null;

export const Loading = ({ error }: { error?: string }) => (
  <div className="px-5 py-10 md:px-10">{error ? <Problem>{error}</Problem> : <p className="text-soft">Loading…</p>}</div>
);

export function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <label className="block">
      <span className="mb-1 block text-sm font-medium">{label}</span>
      {children}
      {hint && <span className="mt-1 block text-sm text-soft">{hint}</span>}
    </label>
  );
}

export function Check({ label, hint, ...p }: { label: ReactNode; hint?: ReactNode; checked: boolean; onChange: (v: boolean) => void; disabled?: boolean }) {
  return (
    <label className="flex items-start gap-3">
      <input type="checkbox" className="mt-1" checked={p.checked} disabled={p.disabled} onChange={(e) => p.onChange(e.target.checked)} />
      <span>
        <span className="font-medium">{label}</span>
        {hint && <span className="block text-sm text-soft">{hint}</span>}
      </span>
    </label>
  );
}

export function Dialog({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    const d = ref.current;
    d?.showModal();
    return () => d?.close();
  }, []);
  return (
    <dialog
      ref={ref}
      aria-labelledby={id}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      className={cx("m-auto w-[calc(100%-2rem)] rounded-xl border border-line bg-page p-0 text-ink backdrop:bg-black/50", wide ? "max-w-3xl" : "max-w-xl")}
    >
      <div className="flex items-center justify-between gap-3 border-b border-line px-5 py-3.5">
        <h2 id={id}>{title}</h2>
        <button type="button" aria-label="Close" onClick={onClose} className="rounded-md p-1.5 hover:bg-wash">
          <X size={18} />
        </button>
      </div>
      <div className="max-h-[75vh] overflow-y-auto px-5 py-5">{children}</div>
    </dialog>
  );
}

const WORDS: Record<string, string> = {
  planning: "Planning", needs_input: "Needs your answer", planned: "Plan ready", running: "Working", waiting_approval: "Needs approval",
  paused: "Paused", verifying: "Checking", completed: "Done", needs_review: "Check the result", failed: "Failed", cancelled: "Cancelled",
  pending: "Waiting", done: "Done", blocked: "Blocked", draft: "Draft", deployed: "Deployed", published: "Published", retired: "Retired",
  active: "Active", achieved: "Achieved", abandoned: "Dropped", passed: "Passed", ok: "Connected", error: "Not working", unchecked: "Not checked",
  todo: "To do", doing: "In progress",
};
const NEEDS_USER = new Set(["needs_input", "planned", "waiting_approval", "needs_review"]);
const BAD = new Set(["failed", "blocked", "error"]);
const GOOD = new Set(["completed", "done", "deployed", "achieved", "passed", "ok", "active", "published"]);

export function Status({ value }: { value: string }) {
  return (
    <span
      className={cx(
        "inline-block rounded px-2 py-0.5 text-sm font-medium whitespace-nowrap",
        BAD.has(value) ? "bg-rose-wash text-rose" : NEEDS_USER.has(value) ? "bg-amber-wash text-amber" : GOOD.has(value) ? "bg-wash text-accent" : "bg-page text-soft ring-1 ring-line ring-inset",
      )}
    >
      {WORDS[value] ?? value.replaceAll("_", " ")}
    </span>
  );
}

const TIER: Record<string, string> = {
  read: "Reads", draft: "Drafts", reversible_write: "Changes files", external: "Sends outside", high_impact: "Blocked",
};
export const Tier = ({ value }: { value: string }) => (
  <span className={cx("rounded px-2 py-0.5 text-sm", value === "external" || value === "high_impact" ? "bg-rose-wash text-rose" : value === "reversible_write" ? "bg-amber-wash text-amber" : "bg-wash text-accent")}>
    {TIER[value] ?? value}
  </span>
);

/** One segment per task, filled as its work finishes. */
export function Progress({ tasks, size = 44, label }: { tasks: { title: string; status: string }[]; size?: number; label?: string }) {
  const n = Math.max(tasks.length, 1);
  const c = 50;
  const arc = (i: number, r1: number, r2: number) => {
    const gap = n > 1 ? 0.045 : 0;
    const a = (i / n) * 2 * Math.PI - Math.PI / 2 + gap;
    const b = ((i + 1) / n) * 2 * Math.PI - Math.PI / 2 - gap - (n === 1 ? 0.002 : 0);
    const big = b - a > Math.PI ? 1 : 0;
    const p = (r: number, t: number) => `${(c + r * Math.cos(t)).toFixed(2)} ${(c + r * Math.sin(t)).toFixed(2)}`;
    return `M${p(r1, a)} A${r1} ${r1} 0 ${big} 1 ${p(r1, b)} L${p(r2, b)} A${r2} ${r2} 0 ${big} 0 ${p(r2, a)}Z`;
  };
  const fill = (s: string) =>
    s === "done" ? "var(--fill)" : s === "failed" || s === "blocked" ? "var(--rose)" : s === "waiting_approval" ? "var(--amber)" : s === "running" ? "var(--fill)" : "var(--line)";
  const done = tasks.filter((t) => t.status === "done").length;
  return (
    <svg viewBox="0 0 100 100" width={size} height={size} role="img" aria-label={label ?? `${done} of ${tasks.length} tasks done`} className="shrink-0">
      {(tasks.length ? tasks : [{ title: "", status: "pending" }]).map((t, i) => (
        <path key={i} d={arc(i, 48, 22)} fill={fill(t.status)} className={t.status === "running" ? "seg-live" : undefined}>
          {t.title && <title>{`${t.title}: ${WORDS[t.status] ?? t.status}`}</title>}
        </path>
      ))}
    </svg>
  );
}

export function RunRow({ run }: { run: Row }) {
  return (
    <li>
      <Link to={`/runs/${run.id}`} className="flex items-center gap-4 px-4 py-3 hover:bg-wash/50">
        <Progress tasks={run.tasks ?? []} size={36} />
        <span className="min-w-0 flex-1">
          <span className="block truncate font-medium">{run.title}</span>
          <span className="block truncate text-sm text-soft">
            {run.simulated ? "Mock model. " : ""}
            {run.status_detail}
          </span>
        </span>
        <Status value={run.status} />
      </Link>
    </li>
  );
}

/** Small, safe Markdown: headings, lists, quotes, bold and code. Never renders HTML or images. */
export function Markdown({ text, sources }: { text: string; sources?: Record<string, Row> }) {
  const inline = (s: string) =>
    s.split(/(\*\*[^*]+\*\*|`[^`]+`|\[S\d+(?:, S\d+)*\])/g).map((p, i) => {
      if (/^\*\*.+\*\*$/.test(p)) return <strong key={i}>{p.slice(2, -2)}</strong>;
      if (/^`.+`$/.test(p)) return <code key={i} className="rounded bg-page px-1">{p.slice(1, -1)}</code>;
      if (/^\[S\d/.test(p))
        return (
          <span key={i} className="text-sm whitespace-nowrap">
            {p.slice(1, -1).split(", ").map((r) => {
              const src = sources?.[r];
              return src && /^https?:/.test(src.url) ? (
                <a key={r} href={src.url} target="_blank" rel="noreferrer noopener" title={src.title} className="ml-1 rounded bg-wash px-1 text-accent underline">{r}</a>
              ) : (
                <span key={r} className="ml-1 text-soft">{r}</span>
              );
            })}
          </span>
        );
      return p;
    });
  const blocks: ReactNode[] = [];
  let list: { ordered: boolean; items: ReactNode[] } | null = null;
  const flush = () => {
    if (!list) return;
    const Tag = list.ordered ? "ol" : "ul";
    blocks.push(<Tag key={blocks.length} className={cx("my-2 space-y-1 pl-5", list.ordered ? "list-decimal" : "list-disc")}>{list.items}</Tag>);
    list = null;
  };
  text.split("\n").forEach((line, i) => {
    const li = /^\s*(?:([-*])|\d+[.)])\s+(.*)/.exec(line);
    if (li) {
      const ordered = !li[1];
      if (list && list.ordered !== ordered) flush();
      list ??= { ordered, items: [] };
      list.items.push(<li key={i}>{inline(li[2])}</li>);
      return;
    }
    flush();
    const h = /^(#{1,6})\s+(.*)/.exec(line);
    const q = /^\s*>\s?(.*)/.exec(line);
    if (h) blocks.push(h[1].length === 1 ? <h2 key={blocks.length}>{inline(h[2])}</h2> : <h3 key={blocks.length} className="mt-4">{inline(h[2])}</h3>);
    else if (q) blocks.push(<blockquote key={blocks.length} className="my-1 ml-5 bg-page px-3 py-1.5 text-soft">{inline(q[1])}</blockquote>);
    else if (line.trim()) blocks.push(<p key={blocks.length} className="my-2">{inline(line)}</p>);
  });
  flush();
  return <div className="max-w-prose break-words">{blocks}</div>;
}
