// Photo Box
// Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
//
// A walk through the real screens in a phone-sized browser, with screenshots of
// every screen at phone and desktop width. Uses Edge or Chrome through the
// DevTools protocol with Node's built-in WebSocket: nothing to install.
//
//   node tests/browser/walk.mjs --base http://127.0.0.1:8791 --samples DIR --out docs/screens
//
// Run it through tests/run_browser_walk.py, which starts a fresh Box first.

import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';

const args = Object.fromEntries(process.argv.slice(2).reduce((acc, v, i, a) => (v.startsWith('--') ? [...acc, [v.slice(2), a[i + 1]]] : acc), []));
const BASE = args.base;
const SAMPLES = resolve(args.samples);
const OUT = resolve(args.out);
mkdirSync(OUT, { recursive: true });

const BROWSERS = [
  process.env.PHOTOBOX_BROWSER,
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  '/usr/bin/chromium', '/usr/bin/google-chrome',
].filter(Boolean);
const exe = BROWSERS.find((p) => existsSync(p));
if (!exe) {
  console.log('SKIP no Edge or Chrome found');
  process.exit(0);
}

const PHONE = { width: 390, height: 844, deviceScaleFactor: 2, mobile: true };
const DESK = { width: 1280, height: 860, deviceScaleFactor: 1, mobile: false };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let failures = 0;
const check = (ok, what) => {
  console.log(`${ok ? 'PASS' : 'FAIL'} ${what}`);
  if (!ok) failures++;
};

const profile = mkdtempSync(join(tmpdir(), 'pb-browser-'));
const proc = spawn(exe, ['--headless=new', '--remote-debugging-port=0', `--user-data-dir=${profile}`, '--no-first-run', '--disable-gpu', '--hide-scrollbars', '--mute-audio', 'about:blank'], { stdio: 'ignore' });
let port;
for (let i = 0; i < 100 && !port; i++) {
  await sleep(100);
  const f = join(profile, 'DevToolsActivePort');
  if (existsSync(f)) port = readFileSync(f, 'utf8').split('\n')[0].trim();
}
const version = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json();
const ws = new WebSocket(version.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener('open', r, { once: true }));
let nextId = 1;
const waiting = new Map();
const listeners = [];
ws.addEventListener('message', (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.id && waiting.has(msg.id)) {
    const { ok, fail } = waiting.get(msg.id);
    waiting.delete(msg.id);
    if (msg.error) fail(new Error(msg.error.message));
    else ok(msg.result);
  } else if (msg.method) listeners.forEach((l) => l(msg));
});
const send = (method, params = {}, sessionId) => new Promise((ok, fail) => {
  const id = nextId++;
  waiting.set(id, { ok, fail });
  ws.send(JSON.stringify({ id, method, params, sessionId }));
});

const { targetId } = await send('Target.createTarget', { url: 'about:blank' });
const { sessionId } = await send('Target.attachToTarget', { targetId, flatten: true });
const S = (m, p) => send(m, p, sessionId);
await S('Page.enable');
await S('Runtime.enable');
await S('DOM.enable');

async function viewport(v) {
  await S('Emulation.setDeviceMetricsOverride', v);
  await S('Emulation.setTouchEmulationEnabled', { enabled: v.mobile });
}
async function js(expression) {
  const r = await S('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception ? r.exceptionDetails.exception.description : r.exceptionDetails.text);
  return r.result.value;
}
async function waitFor(expr, what, ms = 20000) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    try { if (await js(expr)) return true; } catch (_) { /* page loading */ }
    await sleep(150);
  }
  throw new Error(`timed out waiting for ${what}`);
}
async function go(hash, h1) {
  await js(`location.hash = ${JSON.stringify(hash)}`);
  if (h1) await waitFor(`(document.querySelector('main h1')||{}).textContent && document.querySelector('main h1').textContent.includes(${JSON.stringify(h1)})`, h1);
  await settle();
}
async function load(url, h1) {
  await S('Page.navigate', { url: 'about:blank' });
  await waitFor(`location.href === 'about:blank'`, 'blank page');
  await S('Page.navigate', { url });
  await waitFor(`document.readyState === 'complete' && !document.querySelector('.loading')`, 'page load');
  if (h1) await waitFor(`(document.querySelector('main h1')||{}).textContent && document.querySelector('main h1').textContent.includes(${JSON.stringify(h1)})`, h1);
  await settle();
}
async function settle() {
  await waitFor(`Array.from(document.images).every((i) => i.complete)`, 'images', 15000).catch(() => {});
  await sleep(250);
}
let current = PHONE;
async function shot(name, full) {
  if (full) {
    await js(`document.querySelectorAll('img[loading=lazy]').forEach((i) => { i.loading = 'eager'; })`);
    await settle();
    const m = await S('Page.getLayoutMetrics');
    const h = Math.min(Math.ceil(m.cssContentSize.height), 7000);
    await S('Emulation.setDeviceMetricsOverride', { ...current, height: Math.max(current.height, h) });
    await settle();
  }
  const data = await S('Page.captureScreenshot', { format: 'png' });
  writeFileSync(join(OUT, `${name}.png`), Buffer.from(data.data, 'base64'));
  if (full) await S('Emulation.setDeviceMetricsOverride', current);
}
async function both(name, full = true) {
  for (const [v, label] of [[PHONE, 'phone'], [DESK, 'desktop']]) {
    current = v;
    await viewport(v);
    await settle();
    await shot(`${name}-${label}`, full);
  }
  current = PHONE;
  await viewport(PHONE);
  await settle();
}
async function fill(sel, value) {
  await js(`(() => { const e = document.querySelector(${JSON.stringify(sel)}); e.value = ${JSON.stringify(value)}; e.dispatchEvent(new Event('input', {bubbles:true})); e.dispatchEvent(new Event('change', {bubbles:true})); })()`);
}
async function clickText(text, scope = 'button, a') {
  const ok = await js(`(() => { const e = Array.from(document.querySelectorAll(${JSON.stringify(scope)})).find((x) => x.textContent.trim() === ${JSON.stringify(text)}); if (!e) return false; e.click(); return true; })()`);
  if (!ok) throw new Error(`no ${scope} labelled "${text}"`);
  await sleep(200);
}
async function setFiles(sel, files) {
  const doc = await S('DOM.getDocument', { depth: 1 });
  const { nodeId } = await S('DOM.querySelector', { nodeId: doc.root.nodeId, selector: sel });
  await S('DOM.setFileInputFiles', { nodeId, files });
}
async function apiCall(method, path, body) {
  return js(`(async () => {
    const s = await (await fetch('/pb/1/session')).json();
    const r = await fetch(${JSON.stringify(path)}, { method: ${JSON.stringify(method)}, headers: { 'Content-Type': 'application/json', 'X-PB-Request': '1', 'X-PB-CSRF': s.csrf }, body: ${body === undefined ? 'undefined' : JSON.stringify(JSON.stringify(body))} });
    return await r.json();
  })()`);
}
async function signOut() {
  await apiCall('POST', '/pb/1/session/signout', {});
}
async function signIn(name, pass) {
  await load(`${BASE}/#/signin`, 'Sign in');
  await fill('input[autocomplete=username]', name);
  await fill('input[autocomplete=current-password]', pass);
  await clickText('Sign in');
  await waitFor(`location.hash === '#/photos' && document.querySelector('main h1') && document.querySelector('nav')`, 'signed in');
  await settle();
}
async function uploadThroughPage(files, expected) {
  await setFiles('#pick-files', files);
  await waitFor(`document.querySelectorAll('.up').length === ${files.length} && document.querySelectorAll('.up.done, .up.duplicate, .up.refused, .up.failed').length === ${files.length}`, 'uploads to finish', 60000);
  const failed = await js(`Array.from(document.querySelectorAll('.up.failed, .up.refused')).map((x) => x.textContent)`);
  check(failed.length === 0, `phone upload of ${files.length} files with no failures ${failed.join(' | ')}`);
  await waitFor(`document.querySelectorAll('.tile').length >= ${expected}`, 'timeline tiles', 20000);
}

try {
  const samples = readdirSync(SAMPLES).filter((n) => /\.(jpg|png|mp4)$/i.test(n)).sort().map((n) => join(SAMPLES, n));
  await viewport(PHONE);
  await S('Emulation.setUserAgentOverride', { userAgent: 'Mozilla/5.0 (Linux; Android 15; Pixel) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Mobile Safari/537.36' });

  // 1. set up a Box
  await load(`${BASE}/`, 'Set up a Photo Box');
  await both('01-setup');
  await fill('input[placeholder="The Martin family photos"]', 'The Martin family photos');
  await js(`document.querySelectorAll('form input[type=text]')[1].value = 'Pat Martin'`);
  const passes = 'blue kettle orchard';
  await js(`document.querySelectorAll('input[type=password]').forEach((e) => { e.value = ${JSON.stringify(passes)}; })`);
  await js(`document.querySelectorAll('input[type=number]')[0].value = '2'; document.querySelectorAll('input[type=number]')[1].value = '0.3';`);
  await fill('input[type=date]', '2024-03-15');
  await clickText('Set up the Box');
  await waitFor(`location.hash === '#/host' && document.querySelector('main h1') && document.querySelector('main h1').textContent === 'Host'`, 'host console');
  await settle();
  check(true, 'Box set up through the page');
  await both('02-host-new');

  // 2. the host adds photos and a video from a phone-sized screen
  await go('#/photos', 'Photos');
  await both('03-photos-empty');
  await uploadThroughPage(samples, samples.length);
  check(await js(`document.querySelectorAll('.tile').length`) === samples.length, `${samples.length} tiles in the timeline`);
  check(await js(`document.querySelectorAll('.tile .tag').length`) === 1, 'the video shows with its length');
  await both('04-photos-timeline');
  await js(`document.querySelectorAll('.tile')[1].click()`);
  await waitFor(`!document.getElementById('overlay').hidden && document.querySelector('.vstage img')`, 'viewer');
  await settle();
  await both('05-viewer', false);
  await js(`document.querySelector('.vbar .vbtn').click()`);

  // 3. invitations
  const ann = await apiCall('POST', '/pb/1/host/invites', { name: 'Ann Martin', kind: 'adult', allotment_bytes: 400e6 });
  const ben = await apiCall('POST', '/pb/1/host/invites', { name: 'Ben Okafor', kind: 'adult', allotment_bytes: 300e6, host_may_view: true });
  await go('#/host', 'Host');
  for (const inv of [ann, ben]) if (!inv.link) throw new Error(`invitation refused: ${inv.error}`);
  await js(`document.querySelector('#invite input[type=text]').value = 'Dana Martin'; document.querySelector('#invite input[type=number]').value = '0.2';`);
  await clickText('Make the invitation link');
  await waitFor(`document.querySelector('#invite .linkbox')`, 'invitation link');
  await js(`document.getElementById('invite').scrollIntoView()`);
  await both('06-host-invite');
  await signOut();

  // 4. Ann joins and adds photos
  await load(`${BASE}${ann.link}`, 'has invited you');
  await both('07-join');
  await js(`document.querySelectorAll('input[type=password]').forEach((e) => { e.value = 'ann river stone'; })`);
  await js(`document.querySelector('input[type=checkbox]').checked = true`);
  await clickText('Accept and join');
  await waitFor(`location.hash === '#/photos' && document.querySelector('main h1')`, 'Ann signed in');
  await settle();
  await uploadThroughPage(samples.slice(0, 6), 6);
  const annSession = await js(`fetch('/pb/1/session').then((r) => r.json())`);
  const tl = await js(`fetch('/pb/1/photos/timeline').then((r) => r.json())`);
  const album = await apiCall('POST', '/pb/1/photos/albums', { title: 'Summer at the lake' });
  await apiCall('POST', `/pb/1/photos/albums/${album.id}`, { add: tl.items.slice(0, 4).map((i) => i.hash) });
  await apiCall('POST', '/pb/1/photos/albums', { title: 'Grandma\u2019s garden' });
  const people = await js(`fetch('/pb/1/people').then((r) => r.json())`);
  const host = people.people.find((p) => p.role === 'host');
  await apiCall('POST', `/pb/1/photos/albums/${album.id}/share`, { with: [host.id] });
  await go('#/albums', 'Albums');
  await both('08-albums');
  await go(`#/album/${annSession.account.id}/${album.id}`, 'Summer at the lake');
  await both('09-album');
  await apiCall('POST', '/pb/1/terms/proposals', { changes: { allotment_bytes: 500e6 } });
  await go('#/account', 'Ann Martin');
  await both('10-account');

  // 5. a child, accepted by Ann as guardian
  await signOut();
  await signIn('Pat Martin', passes);
  const cleo = await apiCall('POST', '/pb/1/host/invites', { name: 'Cleo Martin', kind: 'child', allotment_bytes: 200e6, guardian: annSession.account.id, handover_on: '2038-09-01' });
  if (!cleo.link) throw new Error(`invitation refused: ${cleo.error}`);
  await signOut();
  await load(`${BASE}${cleo.link}`, 'has invited a child');
  await both('11-join-child');
  await js(`const p = document.querySelectorAll('input[type=password]'); p[0].value = 'cleo sunny meadow'; p[1].value = 'cleo sunny meadow'; p[2].value = 'ann river stone';`);
  await js(`document.querySelector('input[type=checkbox]').checked = true`);
  await clickText('Accept and open the account');
  await waitFor(`location.hash === '#/photos' && document.querySelector('main h1')`, 'Cleo signed in');
  await settle();
  await uploadThroughPage(samples.slice(6, 9), 3);
  await go('#/account', 'Cleo Martin');
  check(await js(`document.querySelector('.switch.disabled') !== null`), 'the security switch is greyed out on a child\'s account');
  await both('12-account-child');
  await signOut();

  // 6. the host looks at the child's photos, and Cleo sees it
  await signIn('Pat Martin', passes);
  await go('#/host', 'Host');
  await both('13-host');
  const cleoId = (await js(`fetch('/pb/1/people').then((r) => r.json())`)).people.find((p) => p.name === 'Cleo Martin').id;
  await go(`#/look/${cleoId}`, "Cleo Martin's photos");
  await both('14-host-look');
  await js(`document.querySelector('.tile').click()`);
  await waitFor(`!document.getElementById('overlay').hidden`, 'viewer');
  await settle();
  await js(`document.querySelector('.vbar .vbtn').click()`);
  await go('#/box', 'How this Box is doing');
  await both('15-box-health');
  await go('#/albums', 'Albums');
  check(await js(`document.querySelectorAll('.album').length`) === 1, 'the album Ann shared shows for the host');
  await signOut();
  await signIn('Cleo Martin', 'cleo sunny meadow');
  await go('#/account', 'Cleo Martin');
  const looked = await js(`fetch('/pb/1/view/looked').then((r) => r.json())`);
  check(looked.views.some((v) => v.scope === 'archive') && looked.views.some((v) => v.scope === 'file'), 'Cleo sees the look and the full-size open');
  await signOut();
  await load(`${BASE}/#/signin`, 'Sign in');
  await both('00-signin');
  if (args.setup) {
    await load(args.setup, 'Set up this device');
    check(await js(`document.querySelector('.code-big').textContent.trim().split(' ').length === 4`), 'the phone setup page shows the 4-group code');
    // The page itself may not fetch anything (its policy allows no connections), so check from here.
    const crt = await fetch(new URL('home-signer.crt', args.setup));
    check(crt.ok && crt.headers.get('content-type') === 'application/x-x509-ca-cert' && (await js(`!!document.querySelector('a[href="/home-signer.crt"]')`)), 'the phone setup page offers the certificate');
    await both('16-phone-setup');
  }
} catch (e) {
  console.log(`FAIL ${e.message}`);
  failures++;
} finally {
  try { await send('Browser.close'); } catch (_) { /* gone */ }
  proc.kill();
  await sleep(300);
  try { rmSync(profile, { recursive: true, force: true }); } catch (_) { /* locked */ }
}
console.log(failures ? `${failures} failure(s)` : 'Browser walk passed');
process.exit(failures ? 1 : 0);
