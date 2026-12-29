import { useState } from "react";
import { type Row, useData } from "../api";
import { Button, Dialog, List, Loading, Markdown, Section } from "../ui";

function Viewer({ doc, sources, onClose }: { doc: Row; sources?: Record<string, Row>; onClose: () => void }) {
  const { data, error } = useData<string>(`/artifacts/${doc.id}`);
  const [copied, setCopied] = useState(false);
  return (
    <Dialog title={doc.title} onClose={onClose} wide>
      {data === null ? <Loading error={error} /> : (
        <>
          {doc.simulated && <p className="mb-3 rounded bg-amber-wash px-3 py-2 text-amber">Made with the mock model. Nothing here is real.</p>}
          <Markdown text={data} sources={sources} />
          <div className="mt-5 flex items-center gap-3 border-t border-line pt-4">
            <Button small onClick={() => navigator.clipboard.writeText(data).then(() => setCopied(true))}>{copied ? "Copied" : "Copy text"}</Button>
            <span className="text-sm text-soft">Saved on this Mac as {doc.path}</span>
          </div>
        </>
      )}
    </Dialog>
  );
}

export function Documents({ items, sources }: { items: Row[]; sources?: Record<string, Row> }) {
  const [doc, setDoc] = useState<Row | null>(null);
  if (!items.length) return null;
  return (
    <Section title="Documents">
      <List>
        {items.map((a) => (
          <li key={a.id}>
            <button type="button" className="flex w-full justify-between gap-3 px-4 py-3 text-left hover:bg-wash/50" onClick={() => setDoc(a)}>
              <span className="font-medium">{a.title}</span>
              <span className="text-sm text-soft">{a.kind === "draft" ? "Draft, not sent" : a.simulated ? "Mock" : "Document"}</span>
            </button>
          </li>
        ))}
      </List>
      {doc && <Viewer doc={doc} sources={sources} onClose={() => setDoc(null)} />}
    </Section>
  );
}
