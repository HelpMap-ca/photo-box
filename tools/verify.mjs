#!/usr/bin/env node
// Photo Box
// Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
//
// Check a Photo Box take-out. Needs only Node (version 18 or newer).
//
//     node verify.mjs [bag folder]      (the default is ./bag next to this file)
//
// Reads every file again and compares it with its fingerprint (SHA-256),
// checks the tag manifest, the Box's signature over it, and the signature on
// every line of statements.jsonl.
//
// Exit codes: 0 all good, 1 a file changed, is missing or is extra,
// 2 a signature does not match, 3 not a readable bag, 64 wrong usage.

import { createHash, createPublicKey, verify } from 'node:crypto';
import { createReadStream, existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));

function canonical(value) {
  if (value === null || typeof value !== 'object') return JSON.stringify(value);
  if (Array.isArray(value)) return '[' + value.map(canonical).join(',') + ']';
  const keys = Object.keys(value).sort();
  return '{' + keys.map((k) => JSON.stringify(k) + ':' + canonical(value[k])).join(',') + '}';
}

function sha256File(path) {
  return new Promise((ok, fail) => {
    const h = createHash('sha256');
    createReadStream(path)
      .on('data', (b) => h.update(b))
      .on('end', () => ok(h.digest('hex')))
      .on('error', fail);
  });
}

const decode = (p) =>
  p.replace(/%0A/gi, '\n').replace(/%0D/gi, '\r').replace(/%25/g, '%');

function readManifest(path) {
  return readFileSync(path, 'utf8')
    .split('\n')
    .filter((l) => l.length)
    .map((l) => {
      const at = l.indexOf('  ');
      return [l.slice(0, at).trim().toLowerCase(), decode(l.slice(at + 2))];
    });
}

function walk(dir, out = []) {
  if (!existsSync(dir)) return out;
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) walk(p, out);
    else out.push(p);
  }
  return out;
}

function keyFrom(b64) {
  const raw = Buffer.from(b64, 'base64');
  return createPublicKey({ key: { kty: 'OKP', crv: 'Ed25519', x: raw.toString('base64url') }, format: 'jwk' });
}

function sigOk(publicB64, text, sigB64) {
  try {
    return verify(null, Buffer.from(text, 'utf8'), keyFrom(publicB64), Buffer.from(sigB64 || '', 'base64'));
  } catch {
    return false;
  }
}

async function main() {
  const args = process.argv.slice(2);
  if (args.length > 1) {
    console.log('Usage: node verify.mjs [bag folder]');
    return 64;
  }
  const bag = args.length ? resolve(args[0]) : join(here, 'bag');
  if (!existsSync(join(bag, 'bagit.txt')) || !existsSync(join(bag, 'manifest-sha256.txt'))) {
    console.log(`This is not a Photo Box take-out folder: ${bag}`);
    return 3;
  }
  let problems = 0;
  let count = 0;
  let total = 0;
  const listed = new Set();
  for (const [digest, rel] of readManifest(join(bag, 'manifest-sha256.txt'))) {
    listed.add(rel);
    const path = join(bag, ...rel.split('/'));
    if (!existsSync(path)) {
      console.log(`MISSING  ${rel}`);
      problems++;
      continue;
    }
    count++;
    total += statSync(path).size;
    if ((await sha256File(path)) !== digest) {
      console.log(`CHANGED  ${rel}`);
      problems++;
    }
  }
  for (const p of walk(join(bag, 'data'))) {
    const rel = relative(bag, p).split(sep).join('/');
    if (!listed.has(rel)) {
      console.log(`EXTRA    ${rel} (not in the list of fingerprints)`);
      problems++;
    }
  }
  const tagm = join(bag, 'tagmanifest-sha256.txt');
  if (existsSync(tagm)) {
    for (const [digest, rel] of readManifest(tagm)) {
      const path = join(bag, ...rel.split('/'));
      if (!existsSync(path) || (await sha256File(path)) !== digest) {
        console.log(`CHANGED  ${rel} (a list or note file)`);
        problems++;
      }
    }
  }

  let badSigs = 0;
  const sigPath = join(bag, 'photobox-signature.json');
  if (!existsSync(sigPath)) {
    console.log('SIGNATURE  photobox-signature.json is missing');
    badSigs++;
  } else {
    const sig = JSON.parse(readFileSync(sigPath, 'utf8'));
    const { signature, ...unsigned } = sig;
    if (!sigOk(sig.public_key, canonical(unsigned), signature)) {
      console.log("SIGNATURE  the Box's signature does not match");
      badSigs++;
    }
    if (existsSync(tagm) && (await sha256File(tagm)) !== sig.sha256) {
      console.log('SIGNATURE  the tag manifest does not match what the Box signed');
      badSigs++;
    }
    const keyFile = join(dirname(bag), 'box-public-key.txt');
    if (existsSync(keyFile) && readFileSync(keyFile, 'utf8').trim() !== sig.public_key) {
      console.log('SIGNATURE  the signing key is not the Box key in box-public-key.txt');
      badSigs++;
    }
    const statements = join(dirname(bag), 'statements.jsonl');
    if (existsSync(statements)) {
      readFileSync(statements, 'utf8')
        .split('\n')
        .forEach((line, i) => {
          if (!line.trim()) return;
          const rec = JSON.parse(line);
          const { sig: s, ...body } = rec;
          if (!sigOk(sig.public_key, canonical(body), s)) {
            console.log(`SIGNATURE  statements.jsonl line ${i + 1} does not match`);
            badSigs++;
          }
        });
    }
  }

  if (problems === 0) console.log(`All ${count} files match their fingerprints (${total.toLocaleString('en-CA')} bytes).`);
  else console.log(`${problems} problem(s) found. The files listed above are not as the Box stored them.`);
  console.log(`Signatures: ${badSigs ? 'BAD' : 'checked'}.`);
  if (problems) return 1;
  if (badSigs) return 2;
  return 0;
}

main().then(
  (code) => process.exit(code),
  (err) => {
    console.log(`Could not read this take-out: ${err.message}`);
    process.exit(3);
  },
);
