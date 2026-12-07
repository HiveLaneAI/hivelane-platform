import { readFile, writeFile, mkdir } from "node:fs/promises";
import assert from "node:assert/strict";
const target = new URL("../src/hivelane/web/vendor/", import.meta.url);
await mkdir(target, { recursive: true });
const files = [
  ["marked/lib/marked.esm.js", "marked.js"],
  ["marked/LICENSE", "marked-LICENSE"],
  ["dompurify/dist/purify.es.mjs", "dompurify.js"],
  ["dompurify/LICENSE", "dompurify-LICENSE"],
  ["dompurify/LICENSE-MPL", "dompurify-LICENSE-MPL"],
];
for (const [source, destination] of files) {
  const expected = await readFile(new URL("../node_modules/" + source, import.meta.url));
  const path = new URL(destination, target);
  if (process.argv.includes("--check")) assert.deepEqual(await readFile(path), expected, destination);
  else await writeFile(path, expected);
}
