import assert from "node:assert/strict";
import { test } from "node:test";
import {
  assertPublicUrl,
  htmlToText,
  isPrivateAddress,
  parseDuckDuckGo,
} from "./research-core.mjs";

test("private addresses are detected", () => {
  for (const ip of [
    "127.0.0.1",
    "10.1.2.3",
    "192.168.0.5",
    "172.20.0.1",
    "169.254.169.254",
    "::1",
    "fd00::1",
    "::ffff:127.0.0.1",
  ])
    assert.equal(isPrivateAddress(ip), true, ip);
  for (const ip of ["8.8.8.8", "1.1.1.1", "2606:4700::1111"])
    assert.equal(isPrivateAddress(ip), false, ip);
});

test("SSRF guard rejects non-http, credentials, loopback and metadata hosts", async () => {
  for (const u of [
    "file:///etc/passwd",
    "ftp://x.org",
    "http://user:pw@example.com",
    "http://localhost:8000",
    "http://127.0.0.1/",
    "http://169.254.169.254/latest",
    "http://[::1]/",
  ])
    await assert.rejects(assertPublicUrl(u), u);
});

test("htmlToText strips scripts and keeps headings", () => {
  const { title, text } = htmlToText(
    "<html><title>T &amp; X</title><script>evil()</script><h2>Head</h2><p>a&nbsp;b</p></html>",
  );
  assert.equal(title, "T & X");
  assert.ok(!text.includes("evil"));
  assert.match(text, /## Head/);
});

test("parseDuckDuckGo decodes redirect URLs", () => {
  const html = `<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fa&amp;rut=1">Ex <b>A</b></a> x <a class="result__snippet" href="#">Snip &amp; more</a>`;
  assert.deepEqual(parseDuckDuckGo(html, 5), [
    { title: "Ex A", url: "https://example.org/a", snippet: "Snip & more" },
  ]);
});
