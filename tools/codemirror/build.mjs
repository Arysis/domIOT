// Bundles entry.js into the studio's codemirror.js, with the licenses of what is in it.
import { build } from "esbuild";
import { readFileSync, readdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const ui = join(here, "../../src/domiot/data/ui");

const result = await build({
  absWorkingDir: here,
  entryPoints: ["entry.js"],
  outfile: join(ui, "codemirror.js"),
  bundle: true,
  minify: true,
  format: "iife",
  globalName: "CM",
  target: "es2022",
  legalComments: "none",
  metafile: true,
  banner: { js: "/* CodeMirror 6 and Lezer (MIT, see LICENSE.codemirror), bundled by tools/codemirror */" },
});

// Every package that ended up in the file
const packages = new Set(Object.keys(result.metafile.inputs)
  .map((path) => /node_modules\/((?:@[^/]+\/)?[^/]+)\//.exec(path)?.[1]).filter(Boolean));
const parts = [...packages].sort().map((name) => {
  const folder = join(here, "node_modules", name);
  const { version, license } = JSON.parse(readFileSync(join(folder, "package.json"), "utf8"));
  const file = readdirSync(folder).find((f) => /^licen[sc]e/i.test(f));
  if (license !== "MIT" || !file) throw new Error(`${name}: ${license}, check its license`);
  return `${name} ${version}\n\n${readFileSync(join(folder, file), "utf8").trim()}\n`;
});
writeFileSync(join(ui, "LICENSE.codemirror"), `codemirror.js holds these packages:\n\n${parts.join("\n---\n\n")}`);
console.log(`codemirror.js: ${packages.size} packages`);
