import { describe, expect, it } from "vitest";
import { renderMarkdown } from "../src/lib/markdown";

/** Tags and attributes the renderer builds itself. Every "<" from the input must be escaped. */
const TAGS = new Set(["p", "a", "em", "strong", "del", "code", "pre", "br", "hr", "blockquote", "ul", "ol", "li", "input",
  "h1", "h2", "h3", "h4", "h5", "h6", "table", "thead", "tbody", "tr", "th", "td"]);
const ATTRS = new Set(["href", "title", "target", "rel", "class", "type", "checked", "disabled", "align", "start"]);

/** Every element in the HTML, with its attribute names. Quoted values are skipped. */
function elements(html: string): { tag: string; attrs: string[] }[] {
  const out: { tag: string; attrs: string[] }[] = [];
  for (const m of html.matchAll(/<\/?([^\s>/]+)([^>]*)>/g)) {
    const attrs = [...m[2].replace(/"[^"]*"/g, "").matchAll(/([^\s=/]+)/g)].map((a) => a[1].toLowerCase());
    out.push({ tag: m[1].toLowerCase(), attrs });
  }
  return out;
}

function expectSafe(input: string) {
  const html = renderMarkdown(input);
  for (const el of elements(html)) {
    expect(TAGS, `${el.tag} in ${html}`).toContain(el.tag);
    for (const a of el.attrs) {
      expect(a.startsWith("on"), `${a} in ${html}`).toBe(false);
      expect(ATTRS, `${a} in ${html}`).toContain(a);
    }
  }
  expect(html).not.toMatch(/href="(?!https?:|mailto:|#)/i);
  return html;
}

const RAW_BLOCK_PAYLOADS = [
  "a <script><img src=x onerror=window.__xss=60=1></script>",
  "a <pre><img src=x onerror=window.__xss=61=1>",
  "a <style><img src=x onerror=window.__xss=62=1>",
  "a <textarea><img src=x onerror=window.__xss=63=1>",
  "a <pre><img/src=x/onerror=window.__xss=64>",
  "a <pre><svg/onload=window.__xss=65>",
  "a <pre><a href=javascript:window.__xss=66=1>click</a>",
  "a <pre><meta http-equiv=refresh content=0;url=https://evil.example/?a=b>",
  "a <pre><style x=a=b>*{display:none}</style>",
  "a <pre><b x=a=b>bold",
  "a <pre>\n\n<img src=x onerror=window.__xss=67=1>",
  "a <pre>\n\npara <img src=x onerror=window.__xss=68=1>",
  "a <pre> <iframe src=javascript:parent.__xss=69>",
  "Summary <pre><meta http-equiv=refresh content=0;url=//evil.example/login=1>",
  "x <pre><a href=//evil.example/login=1 style=position:fixed;inset:0;z-index:99999>",
  "Review the pull request. <pre><img src=x onerror=window.__xss=document.domain>\n\nSecond paragraph <img src=x onerror=window.__xss2=7>",
];

const PLAIN_PAYLOADS = [
  "<img src=x onerror=alert(1)>",
  "<script>alert(1)</script>",
  "text <b onmouseover=alert(1)>b</b>",
  "[x](javascript:alert(1))",
  "![x](https://evil.example/a.png)",
  "<a href=\"javascript:alert(1)\">x</a>",
  "- [ ] task <img src=x onerror=1>\n- [x] done",
  "- [ ] loose\n\n- [x] <img src=x onerror=1>",
  "| a | b |\n|---|---|\n| <img src=x onerror=1> | `c` |",
];

describe("renderMarkdown", () => {
  it.each(RAW_BLOCK_PAYLOADS)("escapes text after an inline raw-block tag: %s", (p) => {
    const html = expectSafe(p);
    expect(html).toContain("&lt;");
  });

  it.each(PLAIN_PAYLOADS)("builds no element from the input: %s", (p) => {
    expectSafe(p);
  });

  it("still renders normal Markdown", () => {
    const html = expectSafe("# T\n\n**b** _i_ `c` [l](https://example.com)\n\n- [x] done\n\n```\n<b>\n```");
    expect(html).toContain("<h1>T</h1>");
    expect(html).toContain("<strong>b</strong>");
    expect(html).toContain('<a href="https://example.com"');
    expect(html).toContain('<input checked="" disabled="" type="checkbox">');
    expect(html).toContain("&lt;b&gt;");
  });

  it("does not escape twice", () => {
    expect(renderMarkdown("a & b < c")).toBe("<p>a &amp; b &lt; c</p>\n");
  });
});
