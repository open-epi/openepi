// SPDX-FileCopyrightText: 2026 OpenEPI contributors
// SPDX-License-Identifier: AGPL-3.0-only
// Fails if a package shipped in the web app (production dependencies, transitively) has a
// licence outside the allow-list of ADR 0007. Run from frontend/ after `npm ci`.
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const ALLOWED = new Set(["MIT", "ISC", "BSD-2-Clause", "BSD-3-Clause", "Apache-2.0", "0BSD"]);

const tree = JSON.parse(execFileSync("npm", ["ls", "--omit=dev", "--all", "--json"], { encoding: "utf8" }));
const seen = new Map();
(function walk(deps) {
  for (const [name, info] of Object.entries(deps ?? {})) {
    if (seen.has(name)) continue;
    const pkg = JSON.parse(readFileSync(join("node_modules", name, "package.json"), "utf8"));
    seen.set(name, typeof pkg.license === "string" ? pkg.license : "UNKNOWN");
    walk(info.dependencies);
  }
})(tree.dependencies);

let bad = 0;
for (const [name, licence] of [...seen].sort()) {
  const ok = licence.split(/\s+OR\s+|[()]/).some((l) => ALLOWED.has(l.trim()));
  console.log(`${ok ? "ok " : "BAD"}  ${name}: ${licence}`);
  if (!ok) bad += 1;
}
if (bad) {
  console.error(`${bad} package(s) with a licence outside the allow-list`);
  process.exit(1);
}
