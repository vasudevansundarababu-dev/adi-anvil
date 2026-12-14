#!/usr/bin/env node
/**
 * The only way the copy of the common screen parts changes (task C5c).
 *
 *   node scripts/sync-screen-parts.mjs --from <local clone of the Authoring repository> <commit>
 *
 * It replaces apps/web/vendor/screen-parts with the files of that commit and writes SOURCE.json with the commit and the
 * fingerprint of every file. It never edits a part: a change to a part is made in Authoring first.
 */
import { mkdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';

import { COPY_DIR, PACKAGE_PATH, REPOSITORY, SOURCE_FILE, filesAtCommit, fingerprint } from './screen-parts-copy.mjs';

const args = process.argv.slice(2);
const at = args.indexOf('--from');
const clone = at >= 0 ? args[at + 1] : undefined;
const commit = args.filter((_, i) => i !== at && i !== at + 1)[0];
if (!clone || !commit) {
  console.error('Use: node scripts/sync-screen-parts.mjs --from <local clone of the Authoring repository> <commit>');
  process.exit(2);
}

const { commit: full, files } = filesAtCommit(clone, commit);
if (!Object.keys(files).length) {
  console.error(`No files under ${PACKAGE_PATH} at ${full}.`);
  process.exit(1);
}

rmSync(COPY_DIR, { recursive: true, force: true });
const sums = {};
for (const rel of Object.keys(files).sort()) {
  const target = join(COPY_DIR, rel);
  mkdirSync(dirname(target), { recursive: true });
  writeFileSync(target, files[rel]);
  sums[rel] = fingerprint(files[rel]);
}
const source = {
  about: 'A checked copy. Change the parts in Authoring, then run web/scripts/sync-screen-parts.mjs. Never edit here.',
  repository: REPOSITORY,
  path: PACKAGE_PATH,
  commit: full,
  files: sums,
};
writeFileSync(join(COPY_DIR, SOURCE_FILE), `${JSON.stringify(source, null, 2)}\n`);
console.log(`Copied ${Object.keys(sums).length} files from ${REPOSITORY} at ${full}.`);
