import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { blocks, Markdown } from "../lib/md";

const html = (text: string, caret = false) => renderToStaticMarkup(<Markdown text={text} caret={caret} />);

describe("markdown", () => {
  it("never lets model output inject markup", () => {
    const out = html('<script>alert(1)</script> <img src=x onerror="alert(2)"> **ok**');
    expect(out).not.toContain("<script");
    expect(out).not.toContain("<img");
    expect(out).toContain("&lt;script&gt;");
    expect(out).toContain("<strong>ok</strong>");
  });

  it("only links http(s) URLs", () => {
    expect(html("[x](javascript:alert(1))")).not.toContain("<a");
    expect(html("[docs](https://example.com)")).toContain('<a href="https://example.com" target="_blank" rel="noopener noreferrer">docs</a>');
  });

  it("renders lists, code and paragraphs", () => {
    expect(blocks("a\n\n- one\n- two\n\n1. x\n2. y\n\n```py\nprint(1)\n```").map((b) => b.kind)).toEqual(["p", "ul", "ol", "code"]);
    expect(html("```\n<b>raw</b>\n```")).toContain("<pre><code>&lt;b&gt;raw&lt;/b&gt;</code></pre>");
  });

  it("splits an intro line from the list that follows it", () => {
    expect(blocks("These folders:\n- a\n- b\nand that's all").map((b) => b.kind)).toEqual(["p", "ul", "p"]);
    expect(html("Folders:\n- **Blender**\n- Games")).toContain("<ul><li><strong>Blender</strong></li><li>Games</li></ul>");
  });

  it("puts the streaming caret at the end of the last block", () => {
    const out = html("first\n\nlast", true);
    expect(out.indexOf("caret")).toBeGreaterThan(out.indexOf("last"));
  });
});
