// Bundles entry.js into the studio's esptool.js, with the licenses of what is in it.
import { build } from "esbuild";
import { existsSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const ui = join(here, "../../src/domiot/data/ui");
const LICENSES = ["Apache-2.0", "MIT", "(MIT AND Zlib)", "Apache-2.0 OR MIT"];

const result = await build({
  absWorkingDir: here,
  entryPoints: ["entry.js"],
  outfile: join(ui, "esptool.js"),
  bundle: true,
  minify: true,
  format: "iife",
  globalName: "ESPTOOL",
  target: "es2022",
  legalComments: "none",
  metafile: true,
  banner: { js: "/* esptool-js, by Espressif Systems (Apache-2.0, see LICENSE.esptool), bundled by tools/esptool */" },
});

// Every package that ended up in the file
const packages = new Set(Object.keys(result.metafile.inputs)
  .map((path) => /node_modules\/((?:@[^/]+\/)?[^/]+)\//.exec(path)?.[1]).filter(Boolean));
const parts = [...packages].sort().map((name) => {
  const folder = join(here, "node_modules", name);
  const { version, license } = JSON.parse(readFileSync(join(folder, "package.json"), "utf8"));
  const file = readdirSync(folder).filter((f) => /^licen[sc]e/i.test(f)).sort()[0];
  if (!LICENSES.includes(license)) throw new Error(`${name}: ${license}, check its license`);
  // esptool-js's package has no license file: Apache's text is with its flasher stub
  const text = file ? join(folder, file) : join(here, "node_modules/esp-flasher-stub/LICENSE-APACHE");
  if (!existsSync(text)) throw new Error(`${name}: no license text`);
  return `${name} ${version} (${license})\n\n${readFileSync(text, "utf8").trim()}\n`;
});
writeFileSync(join(ui, "LICENSE.esptool"), `esptool.js holds these packages:\n\n${parts.join("\n---\n\n")}`);
console.log(`esptool.js: ${packages.size} packages`);
