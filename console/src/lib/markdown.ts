/**
 * Markdown to safe HTML for Bob's answers. Raw HTML in the text is shown as text, links work
 * only for http, https and mailto, and images are shown as links (nothing loads by itself).
 * The only tags in the result are the ones marked builds itself.
 *
 * Two independent layers: the renderer below escapes all raw HTML, and `renderMarkdown` passes
 * the result through DOMPurify with an allowlist (lib/sanitize). The page uses only
 * `renderMarkdown`.
 */

import { Marked, type Tokens } from "marked";
import { sanitizeHtml } from "./sanitize";

export function escapeHtml(s: string): string {
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

export function safeHref(href: string | null | undefined): string | undefined {
  if (!href) return undefined;
  const trimmed = href.trim();
  if (/^(https?:|mailto:)/i.test(trimmed)) return trimmed;
  if (/^#[\w-]*$/.test(trimmed)) return trimmed;
  return undefined;
}

const md = new Marked({
  gfm: true,
  breaks: false,
  // After an inline <pre>, <script>, <style> or <textarea> tag, marked marks the following text
  // tokens as "escaped" and the default text renderer then emits them raw. Text from the lexer
  // is never escaped yet, so clear the flag: every text token is escaped when it is rendered.
  walkTokens(token) {
    if (token.type === "text" && "escaped" in token) token.escaped = false;
  },
  renderer: {
    html(token: Tokens.HTML | Tokens.Tag) {
      return escapeHtml(token.text);
    },
    link(token: Tokens.Link) {
      const text = this.parser.parseInline(token.tokens);
      const href = safeHref(token.href);
      if (!href) return text;
      const title = token.title ? ` title="${escapeHtml(token.title)}"` : "";
      return `<a href="${escapeHtml(href)}"${title} target="_blank" rel="noopener noreferrer">${text}</a>`;
    },
    image(token: Tokens.Image) {
      const href = safeHref(token.href);
      const label = escapeHtml(token.text || token.href || "image");
      return href ? `<a href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">[image: ${label}]</a>` : `[image: ${label}]`;
    },
  },
});

/** marked's HTML, before the sanitiser. Only for tests of the first layer. */
export function renderMarkdownUnsanitized(text: string): string {
  return md.parse(text || "", { async: false }) as string;
}

/** Bob's Markdown as HTML that is safe to put in the page. */
export function renderMarkdown(text: string): string {
  return sanitizeHtml(renderMarkdownUnsanitized(text));
}
