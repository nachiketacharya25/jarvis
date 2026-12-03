// Light markdown → React elements. Built from text nodes, never innerHTML, so model output can't inject markup.
import type { ReactNode } from "react";

const INLINE = /(`[^`\n]+`)|(\*\*[^*\n]+\*\*)|(\*[^*\n]+\*)|\[([^\]\n]+)\]\((https?:\/\/[^)\s]+)\)/g;

function inline(s: string, key: string): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let i = 0;
  for (const m of s.matchAll(INLINE)) {
    if (m.index! > last) out.push(s.slice(last, m.index));
    const k = `${key}.${i++}`;
    if (m[1]) out.push(<code key={k}>{m[1].slice(1, -1)}</code>);
    else if (m[2]) out.push(<strong key={k}>{m[2].slice(2, -2)}</strong>);
    else if (m[3]) out.push(<em key={k}>{m[3].slice(1, -1)}</em>);
    else out.push(<a key={k} href={m[5]} target="_blank" rel="noopener noreferrer">{m[4]}</a>);
    last = m.index! + m[0].length;
  }
  if (last < s.length) out.push(s.slice(last));
  return out;
}

function withBreaks(s: string, key: string): ReactNode[] {
  return s.split("\n").flatMap((line, i) => (i ? [<br key={`${key}.br${i}`} />, ...inline(line, `${key}.${i}`)] : inline(line, `${key}.${i}`)));
}

type Block = { kind: "code" | "ul" | "ol" | "p"; body: string };

export function blocks(src: string): Block[] {
  const out: Block[] = [];
  const parts = String(src ?? "").split(/(```[^\n]*\n?[\s\S]*?(?:```|$))/g);
  for (const part of parts) {
    if (!part) continue;
    if (part.startsWith("```")) {
      out.push({ kind: "code", body: part.replace(/^```[^\n]*\n?/, "").replace(/```$/, "").replace(/\n$/, "") });
      continue;
    }
    for (const para of part.split(/\n{2,}/)) {
      // A paragraph can mix an intro line with a list ("These folders:\n- a\n- b"): split it into runs.
      let run: Block | null = null;
      for (const line of para.split("\n")) {
        if (!line.trim()) continue;
        const kind = /^\s*[-*•]\s+/.test(line) ? "ul" : /^\s*\d+[.)]\s+/.test(line) ? "ol" : "p";
        if (run && run.kind === kind) run.body += `\n${line}`;
        else {
          if (run) out.push(run);
          run = { kind, body: line };
        }
      }
      if (run) out.push(run.kind === "p" ? { kind: "p", body: run.body.replace(/^#{1,6}\s+/gm, "") } : run);
    }
  }
  return out;
}

export function Markdown({ text, caret = false }: { text: string; caret?: boolean }) {
  const bs = blocks(text);
  const tail = caret ? <span className="caret" aria-hidden="true" /> : null;
  if (!bs.length) return tail ? <p>{tail}</p> : null;
  return (
    <>
      {bs.map((b, i) => {
        const k = `b${i}`;
        const end = i === bs.length - 1 ? tail : null;
        if (b.kind === "code") return <pre key={k}><code>{b.body}</code>{end}</pre>;
        if (b.kind === "ul" || b.kind === "ol") {
          const items = b.body.split("\n").map((l) => l.replace(b.kind === "ul" ? /^\s*[-*•]\s+/ : /^\s*\d+[.)]\s+/, ""));
          const List = b.kind;
          return (
            <List key={k}>
              {items.map((it, j) => <li key={j}>{inline(it, `${k}.${j}`)}{j === items.length - 1 ? end : null}</li>)}
            </List>
          );
        }
        return <p key={k}>{withBreaks(b.body, k)}{end}</p>;
      })}
    </>
  );
}
