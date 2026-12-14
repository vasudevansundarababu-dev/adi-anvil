/**
 * The checked copy of the common screen parts (task C5c).
 *
 * The parts are made and changed in Authoring's repository, in `packages/screen-parts`. RL Gym keeps a copy of
 * the files of one Authoring commit in `apps/web/vendor/screen-parts`, with `SOURCE.json` naming that commit and the
 * fingerprint of every file. This module holds what the sync script, the source check and the copy test share.
 */
import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

/** The public repository the parts come from. Read without signing in. */
export const REPOSITORY = 'vasudevansundarababu-dev/adi-praxis';
/** Where the parts sit in that repository. */
export const PACKAGE_PATH = 'packages/screen-parts';
/**
 * What is copied: the parts, the theme and the assets the parts name, with the package's own description, and the
 * sample page's made-up content, so that Studio's proof page shows the same content as Authoring's sample page.
 */
export const COPIED = ['src', 'theme', 'assets', 'package.json', 'README.md', 'sample/content.ts', 'sample/chart-samples.ts'];
/** The copy in RL Gym. */
export const COPY_DIR = fileURLToPath(new URL('../vendor/screen-parts/', import.meta.url));
export const SOURCE_FILE = 'SOURCE.json';

export function fingerprint(bytes) {
  return createHash('sha256').update(bytes).digest('hex');
}

/** Every file of the copy as it is on disk, by its path inside the copy, without SOURCE.json. */
export function filesOnDisk(dir = COPY_DIR) {
  const out = {};
  const walk = (at) => {
    for (const name of readdirSync(at).sort()) {
      const path = join(at, name);
      if (statSync(path).isDirectory()) walk(path);
      else {
        const rel = relative(dir, path).split(sep).join('/');
        if (rel !== SOURCE_FILE) out[rel] = fingerprint(readFileSync(path));
      }
    }
  };
  walk(dir);
  return out;
}

export function readSource(dir = COPY_DIR) {
  return JSON.parse(readFileSync(join(dir, SOURCE_FILE), 'utf8'));
}

function isCopied(rel) {
  return COPIED.some((top) => rel === top || rel.startsWith(`${top}/`));
}

/** The files to copy from one commit of a local clone of the Authoring repository: path inside the copy to bytes. */
export function filesAtCommit(clone, commit) {
  const git = (args, encoding = 'utf8') => execFileSync('git', ['-C', clone, ...args], { encoding, maxBuffer: 64 << 20 });
  const full = git(['rev-parse', '--verify', `${commit}^{commit}`]).trim();
  const listed = git(['ls-tree', '-r', '--name-only', full, '--', PACKAGE_PATH]).split('\n').filter(Boolean);
  const files = {};
  for (const path of listed) {
    const rel = path.slice(PACKAGE_PATH.length + 1);
    if (isCopied(rel)) files[rel] = git(['show', `${full}:${path}`], 'buffer');
  }
  return { commit: full, files };
}

/** The same, read from the public repository on GitHub, without signing in. */
export async function filesAtCommitOnGitHub(commit) {
  const tree = await fetch(`https://api.github.com/repos/${REPOSITORY}/git/trees/${commit}?recursive=1`, {
    headers: { accept: 'application/vnd.github+json' },
  });
  if (!tree.ok) throw new Error(`GitHub answered ${tree.status} for the file list of ${commit}.`);
  const listed = (await tree.json()).tree.filter((t) => t.type === 'blob' && t.path.startsWith(`${PACKAGE_PATH}/`));
  const files = {};
  for (const { path } of listed) {
    const rel = path.slice(PACKAGE_PATH.length + 1);
    if (!isCopied(rel)) continue;
    const res = await fetch(`https://raw.githubusercontent.com/${REPOSITORY}/${commit}/${path}`);
    if (!res.ok) throw new Error(`GitHub answered ${res.status} for ${path} at ${commit}.`);
    files[rel] = Buffer.from(await res.arrayBuffer());
  }
  return { commit, files };
}

/** What differs between two lists of fingerprints, in words. Empty when they are the same. */
export function differences(expected, actual, expectedName, actualName) {
  const out = [];
  for (const [rel, sum] of Object.entries(expected)) {
    if (!(rel in actual)) out.push(`${rel} is in ${expectedName} but not in ${actualName}.`);
    else if (actual[rel] !== sum) out.push(`${rel} differs between ${expectedName} and ${actualName}.`);
  }
  for (const rel of Object.keys(actual)) if (!(rel in expected)) out.push(`${rel} is in ${actualName} but not in ${expectedName}.`);
  return out;
}
