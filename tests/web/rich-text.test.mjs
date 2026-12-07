import test from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";
import { createRichTextRenderer } from "../../src/hivelane/web/rich-text.js";

function setup() {
  const dom = new JSDOM("", { url: "https://hivelane.test/" });
  return { dom, renderer: createRichTextRenderer(dom.window) };
}
test("Markdown renders headings, lists, tables, links and literal code", () => {
  const { dom, renderer } = setup();
  const result = renderer.render('# Result\n\n**Correct**\n\n1. First\n2. Second\n\n| Name | Value |\n|---|---|\n| answer | 42 |\n\n```python\nprint("<script>literal</script>")\n```\n\n[Source](https://example.com)');
  assert.equal(result.querySelector("h1").textContent, "Result");
  assert.equal(result.querySelectorAll("ol li").length, 2);
  assert.equal(result.querySelector("td").textContent, "answer");
  assert.match(result.querySelector("code").textContent, /<script>literal<\/script>/);
  assert.equal(result.querySelector("script"), null);
  assert.equal(result.querySelector("a").rel, "noopener noreferrer");
  dom.window.close();
});
test("HTML cannot introduce scripts, handlers, forms, tracking images or unsafe URLs", () => {
  const { dom, renderer } = setup();
  const result = renderer.render('<h2 id="identity" style="position:fixed" onclick="alert(1)">Safe title</h2><script>alert(1)</script><img src="https://tracker.example/" onerror="alert(1)"><iframe src="https://evil.example"></iframe><form><input name="password"></form><svg onload="alert(1)"></svg><a href="javascript:alert(1)">bad</a><a href="data:text/html,evil">data</a><a href="https://example.com">good</a>');
  assert.equal(result.querySelector("h2").textContent, "Safe title");
  assert.equal(result.querySelectorAll("script,img,iframe,form,input,svg,[style],[id],[onclick],[onerror],[onload]").length, 0);
  const links = [...result.querySelectorAll("a")];
  assert.equal(links[0].getAttribute("href"), null);
  assert.equal(links[1].getAttribute("href"), null);
  assert.equal(links[2].getAttribute("href"), "https://example.com");
  dom.window.close();
});
test("HTML export keeps safe formatting and escapes a supplied document title", () => {
  const { dom, renderer } = setup();
  const html = renderer.htmlDocument('## Answer\n\n**42** <script>evil()</script>', '</title><script>evil()</script>');
  const exported = new JSDOM(html);
  assert.equal(exported.window.document.querySelector("h2").textContent, "Answer");
  assert.equal(exported.window.document.querySelector("strong").textContent, "42");
  assert.equal(exported.window.document.querySelector("script"), null);
  assert.equal(exported.window.document.title, '</title><script>evil()</script>');
  exported.window.close(); dom.window.close();
});
