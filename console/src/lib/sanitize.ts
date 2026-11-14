/**
 * The last check before any HTML reaches the page. Bob's Markdown is rendered to HTML by marked
 * with its own escaping (lib/markdown); this is a second, independent layer: DOMPurify parses
 * the HTML and keeps only the tags and attributes the renderer builds, and only http, https,
 * mailto and #fragment links. If a marked quirk ever lets raw HTML through, it stops here.
 */

import createDOMPurify, { type DOMPurify } from "dompurify";

export const ALLOWED_TAGS = [
  "p", "br", "strong", "em", "del", "code", "pre", "blockquote", "ul", "ol", "li",
  "h1", "h2", "h3", "h4", "h5", "h6", "hr", "a",
  "table", "thead", "tbody", "tr", "th", "td",
  "input", // task list check boxes only (see the hook below)
];

export const ALLOWED_ATTR = ["href", "title", "target", "rel", "align", "type", "checked", "disabled", "start"];

/** http, https, mailto, or a fragment in this page. Nothing else, in any letter case. */
export const ALLOWED_URI = /^(?:https?:|mailto:|#)/i;

/** Which attributes each tag may keep; the rest go, even when they are in ALLOWED_ATTR. */
const PER_TAG: Record<string, string[]> = {
  a: ["href", "title", "target", "rel"],
  th: ["align"],
  td: ["align"],
  ol: ["start"],
  input: ["type", "checked", "disabled"],
};

let purifier: DOMPurify | undefined;

function instance(): DOMPurify {
  if (purifier) return purifier;
  const p = createDOMPurify(window);
  p.addHook("uponSanitizeElement", (node, data) => {
    // An input is allowed only as a task list check box.
    if (data.tagName === "input" && (node as Element).getAttribute?.("type") !== "checkbox") {
      node.parentNode?.removeChild(node);
    }
  });
  p.addHook("afterSanitizeAttributes", (node) => {
    const el = node as Element;
    if (!el.tagName) return;
    const tag = el.tagName.toLowerCase();
    const keep = PER_TAG[tag] ?? [];
    for (const name of [...el.getAttributeNames()]) {
      if (!keep.includes(name)) el.removeAttribute(name);
    }
    if (tag === "a") {
      if (el.hasAttribute("href")) {
        el.setAttribute("target", "_blank");
        el.setAttribute("rel", "noopener noreferrer");
      } else {
        el.removeAttribute("target");
        el.removeAttribute("rel");
      }
    }
    if (tag === "input") {
      el.setAttribute("type", "checkbox");
      el.setAttribute("disabled", "");
    }
    const align = el.getAttribute("align");
    if (align !== null && !["left", "center", "right"].includes(align.toLowerCase())) el.removeAttribute("align");
    const start = el.getAttribute("start");
    if (start !== null && !/^\d{1,9}$/.test(start)) el.removeAttribute("start");
  });
  purifier = p;
  return p;
}

/** The HTML with every tag, attribute and URL outside the allowlists removed. */
export function sanitizeHtml(html: string): string {
  return instance().sanitize(html, {
    ALLOWED_TAGS,
    ALLOWED_ATTR,
    ALLOWED_URI_REGEXP: ALLOWED_URI,
    // DOMPurify checks every attribute value that is not on its "URI safe" list against the URL
    // pattern. align and start are plain values (checked in the hook), not URLs.
    ADD_URI_SAFE_ATTR: ["align", "start"],
    ALLOW_DATA_ATTR: false,
    ALLOW_ARIA_ATTR: false,
    ALLOW_UNKNOWN_PROTOCOLS: false,
    RETURN_TRUSTED_TYPE: false,
  }) as string;
}
