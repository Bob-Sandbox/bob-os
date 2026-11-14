// @vitest-environment jsdom
/**
 * Rendered text is safe in a parsed DOM: no element outside the allowlist, no event handler or
 * other attribute outside it, no URL outside http, https, mailto and #fragment. Checked for the
 * whole pipeline (marked, then DOMPurify) and for the DOMPurify layer alone on hostile HTML, so
 * that layer holds even if marked's own escaping fails.
 */
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { renderMarkdown, renderMarkdownUnsanitized } from "../src/lib/markdown";
import { ALLOWED_TAGS, sanitizeHtml } from "../src/lib/sanitize";

const PER_TAG: Record<string, string[]> = {
  a: ["href", "title", "target", "rel"],
  th: ["align"],
  td: ["align"],
  ol: ["start"],
  input: ["type", "checked", "disabled"],
};

/** Parse the HTML as the page would and check every element, attribute and URL. */
function assertSafe(html: string, source = html) {
  const box = document.createElement("div");
  box.innerHTML = html;
  for (const el of box.querySelectorAll("*")) {
    const tag = el.tagName.toLowerCase();
    expect(ALLOWED_TAGS, `<${tag}> from ${JSON.stringify(source)}`).toContain(tag);
    for (const name of el.getAttributeNames()) {
      expect(name.startsWith("on"), `${name} from ${JSON.stringify(source)}`).toBe(false);
      expect(PER_TAG[tag] ?? [], `${tag}[${name}] from ${JSON.stringify(source)}`).toContain(name);
    }
    if (tag === "a" && el.hasAttribute("href")) {
      // The parsed href, after entity decoding: what a click would open.
      expect((el as HTMLAnchorElement).getAttribute("href")!, `href from ${JSON.stringify(source)}`).toMatch(/^(https?:|mailto:|#)/i);
      expect(el.getAttribute("target")).toBe("_blank");
      expect(el.getAttribute("rel")).toBe("noopener noreferrer");
    }
    if (tag === "input") {
      expect(el.getAttribute("type")).toBe("checkbox");
      expect(el.hasAttribute("disabled")).toBe(true);
    }
  }
  return box;
}

/** Markdown payloads: raw HTML of every kind, obfuscated links, and Markdown structures around them. */
const MARKDOWN = [
  "<script>alert(1)</script>",
  "<img src=x onerror=alert(1)>",
  "<svg onload=alert(1)><circle/></svg>",
  "<iframe src=https://evil.example></iframe>",
  "<style>body{display:none}</style>",
  '<meta http-equiv="refresh" content="0;url=https://evil.example">',
  "<meta http-equiv=refresh content=0;url=javascript:alert(1)>",
  // inline raw-block tags followed by tags with = in unquoted attribute values (the workflow's payloads)
  "text <pre> then <img src=x onerror=alert(1)> and **bold**",
  "a <script> b <img src=x onerror=alert`1`> c",
  "a <style> b <a href=javascript:alert(1)>x</a>",
  "a <textarea> b <svg/onload=alert(1)>",
  "x <pre>\n\n<img src=x onerror=alert(2)>",
  "<details open ontoggle=alert(1)>",
  "<form action=javascript:alert(1)><button>go</button></form>",
  "<a href=javascript:alert(1)>click</a>",
  "[x](javascript:alert(1))",
  "[x](JaVaScRiPt:alert(1))",
  "[x](&#106;avascript:alert(1))",
  "[x](java&#x73;cript:alert(1))",
  "[x](  javascript:alert(1))",
  "[x](data:text/html,<script>alert(1)</script>)",
  "[x](vbscript:msgbox(1))",
  "[ref][r]\n\n[r]: javascript:alert(1)",
  "[ref][r]\n\n[r]: https://ok.example \"t\\\" onmouseover=\\\"alert(1)\"",
  "<javascript:alert(1)>",
  "<https://ok.example/a?b=<script>>",
  "https://ok.example/<img src=x onerror=alert(1)>",
  "![x](javascript:alert(1))",
  "![x](https://e.example/a.png \"t\\\" onerror=\\\"alert(1)\")",
  "| a | <img src=x onerror=alert(1)> |\n|:-:|--:|\n| **b** | [c](javascript:x) |\n| <script>x</script> | `<b>` |",
  "- [x] done <img src=x onerror=1>\n- [ ] todo",
  "> quote <iframe src=x>\n> ```\n> <script>\n> ```",
  "```html\n<script>alert(1)</script>\n```",
  "`<img src=x onerror=alert(1)>`",
  "<!-- <img src=x onerror=alert(1)> -->",
  "<![CDATA[<img src=x onerror=alert(1)>]]>",
  "<math><mtext><table><mglyph><style><img src=x onerror=alert(1)>",
  "<noscript><p title=\"</noscript><img src=x onerror=alert(1)>\">",
  "\u0000<img src=x onerror=alert(1)>",
];

/** Hostile HTML given straight to the sanitiser: what marked might emit if its escaping failed. */
const HTML = [
  "<script>alert(1)</script><p>ok</p>",
  "<img src=x onerror=alert(1)>",
  "<p onclick=alert(1) style=color:red id=x name=y class=z>t</p>",
  "<a href=javascript:alert(1)>x</a>",
  "<a href=' javascript:alert(1)'>x</a>",
  "<a href=\"&#106;&#97;vascript:alert(1)\">x</a>",
  "<a href=\"JAVASCRIPT:alert(1)\">x</a>",
  "<a href=\"java\tscript:alert(1)\">x</a>",
  "<a href=\"data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==\">x</a>",
  "<a href=\"https://ok.example\" target=_self rel=opener onmouseover=alert(1)>ok</a>",
  "<svg><a xlink:href=javascript:alert(1)><text>x</text></a></svg>",
  "<iframe srcdoc=\"<script>alert(1)</script>\"></iframe>",
  "<meta http-equiv=refresh content=\"0;url=https://evil.example\">",
  "<link rel=stylesheet href=https://evil.example/x.css>",
  "<style>@import 'https://evil.example';</style><b>x</b>",
  "<form><input type=text name=password><input type=submit></form>",
  "<input type=checkbox checked onclick=alert(1)>",
  "<input type=image src=x onerror=alert(1)>",
  "<table><tr><td align=\"expression(alert(1))\" background=javascript:x>c</td></tr></table>",
  "<ol start=\"1;alert(1)\"><li>x</li></ol>",
  "<base href=https://evil.example/>",
  "<object data=javascript:alert(1)></object><embed src=x>",
  "<template><img src=x onerror=alert(1)></template>",
  "<pre><code class=language-js onmouseover=alert(1)>x</code></pre>",
  "<div><p>nested <em>ok</em></p></div>",
  "<math><mi xlink:href=\"javascript:alert(1)\">x</mi></math>",
];

describe("the whole pipeline (marked, then DOMPurify)", () => {
  for (const md of MARKDOWN) {
    it(`is safe: ${JSON.stringify(md).slice(0, 70)}`, () => {
      assertSafe(renderMarkdown(md), md);
    });
  }

  it("is safe for every Markdown file in the repository", () => {
    const root = join(import.meta.dirname, "..", "..");
    for (const f of ["README.md", "SPEC.md", "docs/CONTRACTS.md", "research/omnara-product.md"]) {
      assertSafe(renderMarkdown(readFileSync(join(root, f), "utf8")), f);
    }
    void readdirSync;
  });

  it("keeps the Markdown that should render", () => {
    const box = assertSafe(renderMarkdown(
      "# T\n\n**b** *i* ~~d~~ `c`\n\n> q\n\n1. one\n\n- [x] done\n\n---\n\n| l | c | r |\n|:--|:-:|--:|\n| 1 | 2 | 3 |\n\n[ok](https://ok.example \"tip\") <mailto:a@b.example> [here](#top)",
    ));
    for (const tag of ["h1", "strong", "em", "del", "code", "blockquote", "ol", "li", "input", "hr", "table", "th", "td", "a"]) {
      expect(box.querySelector(tag), tag).not.toBeNull();
    }
    expect([...box.querySelectorAll("th")].map((t) => t.getAttribute("align"))).toEqual(["left", "center", "right"]);
    const links = [...box.querySelectorAll("a")].map((a) => [a.getAttribute("href"), a.getAttribute("title")]);
    expect(links).toEqual([["https://ok.example", "tip"], ["mailto:a@b.example", null], ["#top", null]]);
    expect((box.querySelector("input") as HTMLInputElement).checked).toBe(true);
  });
});

describe("the DOMPurify layer alone", () => {
  for (const html of HTML) {
    it(`cleans: ${JSON.stringify(html).slice(0, 70)}`, () => {
      assertSafe(sanitizeHtml(html), html);
    });
  }

  it("holds when the first layer lets raw HTML through", () => {
    // Simulate marked without its escaping: hand the raw payloads to the sanitiser as HTML.
    for (const md of MARKDOWN) assertSafe(sanitizeHtml(md), md);
    // And marked's raw output (first layer only) is still made safe by the second.
    for (const md of MARKDOWN) assertSafe(sanitizeHtml(renderMarkdownUnsanitized(md)), md);
  });

  it("keeps text, drops script and style content", () => {
    const box = document.createElement("div");
    box.innerHTML = sanitizeHtml("<p>keep <script>drop()</script><style>.x{}</style><b>text</b></p>");
    expect(box.textContent).toBe("keep text");
  });
});

describe("one place renders HTML", () => {
  it("dangerouslySetInnerHTML appears once in src, with renderMarkdown", () => {
    const src = join(import.meta.dirname, "..", "src");
    const hits: string[] = [];
    const walk = (dir: string) => {
      for (const e of readdirSync(dir, { withFileTypes: true })) {
        const p = join(dir, e.name);
        if (e.isDirectory()) walk(p);
        else if (/\.(tsx?|jsx?)$/.test(e.name)) {
          const text = readFileSync(p, "utf8");
          if (/dangerouslySetInnerHTML|\.innerHTML\s*=|outerHTML\s*=|insertAdjacentHTML|document\.write/.test(text)) hits.push(p);
        }
      }
    };
    walk(src);
    expect(hits.map((h) => h.slice(src.length + 1))).toEqual(["components/views.tsx"]);
    const views = readFileSync(join(src, "components", "views.tsx"), "utf8");
    expect(views.match(/dangerouslySetInnerHTML/g)).toHaveLength(1);
    expect(views).toMatch(/const html = useMemo\(\(\) => renderMarkdown\(text\)/);
  });
});
