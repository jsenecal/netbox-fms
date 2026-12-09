// Copies the pinned D3 build from node_modules into vendor/d3/ so the plugin
// serves it from its own static files. The global `d3` the bundles expect
// (see `external` in bundle.cjs) comes from this file, not from a CDN.
//
// d3.min.js inlines every package in D3's dependency tree, and several of
// them carry notices of their own, so their license texts ship beside it.
const fs = require('fs');
const path = require('path');

const ROOT_PACKAGE = 'd3';
const outDir = path.join(__dirname, 'vendor', ROOT_PACKAGE);

// Node-style lookup. require.resolve() cannot be used here: the D3 packages
// declare `exports` maps that do not expose their package.json.
function findPackageDir(name, fromDir) {
  for (let dir = fromDir; ; dir = path.dirname(dir)) {
    const candidate = path.join(dir, 'node_modules', name);
    if (fs.existsSync(path.join(candidate, 'package.json'))) return candidate;
    if (dir === path.dirname(dir)) throw new Error(`${name} is not installed; run npm install`);
  }
}

// D3's build inlines only ES-module packages. The CommonJS ones in the tree
// (commander, iconv-lite, rw, ...) serve the d3-dsv command-line tools and are
// not part of d3.min.js, so they are left out.
function collectBundledPackages(name, fromDir, seen = new Map()) {
  if (seen.has(name)) return seen;
  const dir = findPackageDir(name, fromDir);
  const manifest = JSON.parse(fs.readFileSync(path.join(dir, 'package.json'), 'utf8'));
  if (!manifest.module) return seen;
  seen.set(name, dir);
  for (const dependency of Object.keys(manifest.dependencies || {})) {
    collectBundledPackages(dependency, dir, seen);
  }
  return seen;
}

function readLicense(dir) {
  return fs.readFileSync(path.join(dir, 'LICENSE'), 'utf8').replace(/\r\n/g, '\n').trim();
}

function thirdPartyNotices(packages) {
  // Most D3 modules share one license text; list each distinct text once.
  const packagesByText = new Map();
  for (const [name, dir] of [...packages].sort(([a], [b]) => a.localeCompare(b))) {
    if (name === ROOT_PACKAGE) continue;
    const text = readLicense(dir);
    packagesByText.set(text, [...(packagesByText.get(text) || []), name]);
  }
  const rule = '-'.repeat(78);
  const sections = [...packagesByText].map(([text, names]) => `${rule}\n${names.join(', ')}\n${rule}\n\n${text}\n`);
  return `d3.min.js bundles the packages below. Their license texts follow.\n\n${sections.join('\n')}`;
}

function main() {
  const packages = collectBundledPackages(ROOT_PACKAGE, __dirname);
  const d3Dir = packages.get(ROOT_PACKAGE);
  fs.mkdirSync(outDir, { recursive: true });
  fs.copyFileSync(path.join(d3Dir, 'dist', 'd3.min.js'), path.join(outDir, 'd3.min.js'));
  fs.writeFileSync(path.join(outDir, 'LICENSE'), `${readLicense(d3Dir)}\n`);
  fs.writeFileSync(path.join(outDir, 'THIRD-PARTY-NOTICES.txt'), thirdPartyNotices(packages));
  console.log(`Vendored ${ROOT_PACKAGE} into ${path.relative(__dirname, outDir)}/`);
}

main();
