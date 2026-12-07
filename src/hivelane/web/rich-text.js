import { marked } from "./vendor/marked.js";
import createDOMPurify from "./vendor/dompurify.js";

const policy = {
  ALLOWED_TAGS: ["p", "br", "strong", "b", "em", "i", "s", "del", "blockquote", "pre", "code", "ul", "ol", "li", "a", "h1", "h2", "h3", "h4", "h5", "h6", "table", "thead", "tbody", "tfoot", "tr", "th", "td", "hr", "details", "summary"],
  ALLOWED_ATTR: ["href", "title", "colspan", "rowspan", "start"],
  ALLOW_DATA_ATTR: false,
  ALLOW_ARIA_ATTR: false,
  RETURN_DOM_FRAGMENT: true,
};

export function createRichTextRenderer(view) {
  const purifier = createDOMPurify(view);
  function render(text) {
    const fragment = purifier.sanitize(marked.parse(text, { gfm: true, breaks: true }), policy);
    for (const link of fragment.querySelectorAll("a")) {
      const href = link.getAttribute("href");
      if (!href) continue;
      try {
        const url = new URL(href, view.location.href);
        if (!["https:", "http:", "mailto:"].includes(url.protocol)) link.removeAttribute("href");
        else { link.setAttribute("target", "_blank"); link.setAttribute("rel", "noopener noreferrer"); }
      } catch { link.removeAttribute("href"); }
    }
    return fragment;
  }
  function htmlDocument(text, title = "Hivelane message") {
    const doc = view.document.implementation.createHTMLDocument(title);
    const meta = doc.createElement("meta"); meta.setAttribute("charset", "utf-8"); doc.head.prepend(meta);
    const viewport = doc.createElement("meta"); viewport.name = "viewport"; viewport.content = "width=device-width,initial-scale=1"; doc.head.append(viewport);
    const style = doc.createElement("style");
    style.textContent = "body{font:16px/1.7 system-ui,sans-serif;max-width:850px;margin:40px auto;padding:0 24px;color:#183c34}pre{overflow:auto;background:#f0f4ed;padding:18px;border-radius:10px}code{font-family:ui-monospace,monospace}table{border-collapse:collapse;max-width:100%;display:block;overflow:auto}td,th{padding:8px 12px;border:1px solid #dce4da}blockquote{border-left:3px solid #789478;margin-left:0;padding-left:18px}a{color:#214f40}";
    doc.head.append(style);
    doc.body.append(render(text));
    return "<!doctype html>\n" + doc.documentElement.outerHTML;
  }
  return { render, htmlDocument };
}
