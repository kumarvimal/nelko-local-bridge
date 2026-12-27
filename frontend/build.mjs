import { build } from 'esbuild';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';

const directory = 'src/nelko_local_bridge/static';
await mkdir(directory, { recursive: true });
const result = await build({ entryPoints: ['frontend/app.js'], outfile: `${directory}/app.js`,
  bundle: true, minify: true, format: 'esm', target: ['safari15.4', 'chrome100', 'firefox100'],
  legalComments: 'external', metafile: true });
await writeFile(`${directory}/app.css`, await readFile('frontend/style.css'));
const packages = new Set();
for (const filename of Object.keys(result.metafile.inputs)) {
  const match = filename.match(/^(.*node_modules\/(?:@[^/]+\/)?[^/]+)\//);
  if (match) packages.add(match[1]);
}
const notices = [];
for (const directory of [...packages].sort()) {
  const pkg = JSON.parse(await readFile(`${directory}/package.json`, 'utf8'));
  let license = '';
  for (const filename of ['LICENSE', 'LICENSE.md', 'LICENSE.txt', 'license', 'license.md']) {
    try { license = await readFile(path.join(directory, filename), 'utf8'); break; } catch {}
  }
  if (!license) throw new Error(`Missing bundled license for ${pkg.name}`);
  notices.push(`${pkg.name} ${pkg.version}\n${license}`);
}
await writeFile('src/nelko_local_bridge/static/THIRD_PARTY_NOTICES.txt', notices.join('\n\n--------------------\n\n'));
console.log(`Built offline editor with notices for ${packages.size} bundled packages.`);
