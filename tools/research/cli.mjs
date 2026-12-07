#!/usr/bin/env node
// Usage:
//   node tools/research/cli.mjs search "query" [limit]
//   node tools/research/cli.mjs fetch  "https://..." [offset]
//   node tools/research/cli.mjs pubmed "query" [limit]
import { pubmedSearch, webFetch, webSearch, UNTRUSTED_NOTICE } from "./research-core.mjs";

const [cmd, arg, extra] = process.argv.slice(2);
if (!cmd || !arg) {
  console.error("usage: cli.mjs <search|fetch|pubmed> <query|url> [limit|offset]");
  process.exit(2);
}
try {
  if (cmd === "search") {
    const { engine, results } = await webSearch(arg, { limit: Number(extra ?? 8) });
    console.log(`${UNTRUSTED_NOTICE}\nengine: ${engine}`);
    results.forEach((r, i) => console.log(`\n${i + 1}. ${r.title}\n   ${r.url}\n   ${r.snippet}`));
  } else if (cmd === "fetch") {
    const r = await webFetch(arg, { offset: Number(extra ?? 0) });
    console.log(
      `${UNTRUSTED_NOTICE}\nurl: ${r.url}\ntitle: ${r.title}\nchars ${r.offset}-${r.offset + r.text.length} of ${r.totalChars}${r.truncated ? " (truncated; pass offset to continue)" : ""}\n\n${r.text}`,
    );
  } else if (cmd === "pubmed") {
    const rs = await pubmedSearch(arg, { limit: Number(extra ?? 6) });
    rs.forEach((r) =>
      console.log(
        `\n- ${r.year} ${r.journal} | ${r.title}\n  ${r.url}\n  Conclusion: ${r.conclusion}`,
      ),
    );
  } else {
    throw new Error(`unknown command ${cmd}`);
  }
} catch (e) {
  console.error(`error: ${e.message}`);
  process.exit(1);
}
