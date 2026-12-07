# Browser dependencies

Pinned npm distributions, served from Hivelane without a runtime CDN dependency:

- Marked 18.3.0 — Markdown parser, MIT license (`marked-LICENSE`).
- DOMPurify 3.5.0 — HTML sanitizer, dual Apache-2.0/MPL-2.0 terms (`dompurify-LICENSE`).

Upstream bytes and notices are retained. Reproduce with `npm ci --ignore-scripts`
and `npm run vendor`; CI runs `npm run vendor:check` against `package-lock.json`.
Node tests use jsdom only as a development dependency. These dependency licenses
do not select a license for the Hivelane project itself.
