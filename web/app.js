// Photo Box. Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
// Plain JavaScript, no build step, nothing loaded from outside the Box.
'use strict';
(function () {
  const app = document.getElementById('app');
  const overlay = document.getElementById('overlay');
  const S = { loaded: false, setup: null, box: null, me: null, csrf: null, guarding: [], isCohost: false, views: {}, people: null };
  const P = { hidden: false, select: false, picked: new Set() };
  const Up = { items: [], active: 0, box: null };
  const T = { job: null, timer: null };

  // ----- small helpers --------------------------------------------------

  const PROPS = new Set(['value', 'checked', 'disabled', 'selected', 'hidden', 'open', 'indeterminate']);
  function el(tag, opts, ...kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(opts || {})) {
      if (v == null || v === false) continue;
      if (k === 'class') n.className = v;
      else if (k === 'text') n.textContent = v;
      else if (k === 'on') for (const [ev, fn] of Object.entries(v)) n.addEventListener(ev, fn);
      else if (k === 'style') Object.assign(n.style, v);
      else if (PROPS.has(k)) n[k] = v;
      else n.setAttribute(k, v === true ? '' : String(v));
    }
    for (const c of kids.flat(Infinity)) {
      if (c == null || c === false) continue;
      n.append(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return n;
  }
  const size = (b) => {
    if (b == null) return '';
    if (b >= 1e9) return (b / 1e9).toFixed(b >= 1e11 ? 0 : 1) + ' GB';
    if (b >= 1e6) return (b / 1e6).toFixed(b >= 1e8 ? 0 : 1) + ' MB';
    if (b >= 1e3) return Math.round(b / 1e3) + ' KB';
    return b + ' bytes';
  };
  const gbValue = (b) => String(Math.round((b / 1e9) * 1000) / 1000);
  const fmt = (d, opts) => d.toLocaleString('en-CA', opts);
  function whenUtc(iso) {
    if (!iso) return '';
    return fmt(new Date(iso), { day: 'numeric', month: 'short', year: 'numeric', hour: 'numeric', minute: '2-digit' });
  }
  function dayUtc(iso) {
    if (!iso) return '';
    return fmt(new Date(iso), { day: 'numeric', month: 'long', year: 'numeric' });
  }
  function timeUtc(iso) {
    return fmt(new Date(iso), { hour: 'numeric', minute: '2-digit' });
  }
  function localParts(t) {
    const m = /^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}))?/.exec(t || '');
    return m ? new Date(+m[1], +m[2] - 1, +m[3], +(m[4] || 12), +(m[5] || 0)) : null;
  }
  function takenText(t) {
    const d = localParts(t);
    return d ? fmt(d, { weekday: 'short', day: 'numeric', month: 'long', year: 'numeric', hour: 'numeric', minute: '2-digit' }) : 'Date not known';
  }
  function dateText(d) {
    const x = localParts(d);
    return x ? fmt(x, { day: 'numeric', month: 'long', year: 'numeric' }) : d;
  }
  function monthLabel(ym) {
    const d = localParts(ym + '-01');
    return d ? fmt(d, { month: 'long', year: 'numeric' }) : 'Date not known';
  }
  const dur = (ms) => {
    const s = Math.round((ms || 0) / 1000);
    return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
  };
  const copyUrl = (item, sz) => `/pb/1/photos/copy/${item.owner}/${item.hash}/${sz}`;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  function toast(msg) {
    const t = document.getElementById('toast');
    t.textContent = msg;
    t.classList.add('show');
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => t.classList.remove('show'), 3200);
  }
  function go(hash) {
    if (location.hash === hash) render();
    else location.hash = hash;
  }
  function meter(part, whole, cls) {
    const pct = whole > 0 ? Math.min(100, (part / whole) * 100) : 0;
    return el('div', { class: 'meter' + (pct > 90 ? ' warn' : '') + (cls ? ' ' + cls : ''), role: 'img', 'aria-label': `${size(part)} of ${size(whole)}` },
      el('i', { style: { width: pct.toFixed(1) + '%' } }));
  }
  function errorLine() {
    return el('p', { class: 'err', role: 'alert', hidden: true });
  }
  function showError(line, e) {
    line.textContent = e.message || String(e);
    line.hidden = false;
  }
  function field(label, input, hint) {
    return el('label', { class: 'field' }, label, hint ? el('span', { class: 'hint', text: hint }) : null, input);
  }
  function busy(button, on, text) {
    if (on) {
      button.dataset.label = button.textContent;
      button.textContent = text || 'Working';
      button.disabled = true;
    } else {
      button.textContent = button.dataset.label || button.textContent;
      button.disabled = false;
    }
  }

  // ----- talking to the Box -------------------------------------------------

  class ApiError extends Error {
    constructor(message, status, data) {
      super(message);
      this.status = status;
      this.data = data;
    }
  }
  async function api(method, path, body) {
    const headers = {};
    let payload;
    if (method !== 'GET') {
      headers['X-PB-Request'] = '1';
      if (S.csrf) headers['X-PB-CSRF'] = S.csrf;
    }
    if (body instanceof Blob) {
      payload = body;
      headers['Content-Type'] = 'application/octet-stream';
    } else if (body !== undefined) {
      payload = JSON.stringify(body);
      headers['Content-Type'] = 'application/json';
    }
    const res = await fetch(path, { method, headers, body: payload, credentials: 'same-origin', cache: 'no-store' });
    let data = null;
    try {
      data = await res.json();
    } catch (_) {
      data = null;
    }
    if (!res.ok) {
      if (res.status === 401 && S.me) {
        S.me = null;
        S.csrf = null;
        S.loaded = false;
        go('#/signin');
      }
      throw new ApiError((data && data.error) || `The Box answered ${res.status}.`, res.status, data);
    }
    return data;
  }
  async function peopleMap() {
    if (!S.people) {
      const d = await api('GET', '/pb/1/people');
      S.people = {};
      for (const p of d.people) S.people[p.id] = p;
    }
    return S.people;
  }
  const nameOf = (id) => (S.people && S.people[id] ? S.people[id].name : 'someone');

  // ----- plain words -------------------------------------------------------

  function describeChanges(c) {
    const parts = [];
    if ('allotment_bytes' in c) parts.push(`space to ${size(c.allotment_bytes)}`);
    if ('host_may_view' in c) parts.push(c.host_may_view ? 'the host may look at the photos' : 'the host may not look at the photos');
    if ('handover_on' in c) parts.push(`hand-over on ${dateText(c.handover_on)}`);
    return parts.join(', ');
  }
  function termsLines(terms, hostName, guardianName) {
    const host = hostName || 'The host';
    const n = terms.notice_days || {};
    const lines = [];
    if (terms.child) {
      lines.push(`This is a child's account, held by ${guardianName || 'a guardian'}. The guardian accepts these terms for the child.` +
        (terms.child.handover_on ? ` It becomes the child's own on ${dateText(terms.child.handover_on)}.` : ''));
    }
    lines.push(`Space: ${size(terms.allotment_bytes)}.`);
    lines.push('Photos are kept as ordinary files on the host\'s computer. In this version they are not sealed.');
    lines.push(terms.host_may_view
      ? `${host} may look at the photos through a screen that records every visit. Each visit shows under Who has looked.`
      : `${host} may not look at the photos. ${host} sees only how much space is used and how many files there are.`);
    lines.push(`${host} cannot delete the photos, cannot cut the space below what is used, and cannot stop a take-out.`);
    lines.push(`Leaving: first a take-out of everything. The archive is then kept ${n.leaving || 30} days in case of a change of mind, then deleted, with a signed receipt.`);
    lines.push(`If the Box closes, everyone gets ${n.closing || 90} days of notice.`);
    lines.push('Nothing is shown on any map.');
    lines.push('Neither side can change these terms alone. A change waits until the other side accepts it.');
    return el('ul', { class: 'lines' }, lines.map((l) => el('li', { text: l })));
  }
  function describe(rec) {
    const b = rec.body || {};
    const who = nameOf;
    switch (rec.type) {
      case 'box-created': return `The Box "${b.name}" was set up.`;
      case 'box-settings': return 'The Box settings changed.';
      case 'account-opened': return `An account was opened for ${who(rec.account)}${b.kind === 'child' ? ' (a child)' : ''}.`;
      case 'invitation': return `An invitation was made for ${b.kind === 'child' ? 'a child' : 'an adult'}, with ${size(b.allotment_bytes)}.`;
      case 'invitation-cancelled': return 'An invitation was cancelled.';
      case 'terms': return `Terms agreed for ${who(rec.account)}: ${size(b.terms.allotment_bytes)}, the host ${b.terms.host_may_view ? 'may' : 'may not'} look.`;
      case 'terms-proposal': return `${who(b.by)} proposed a change for ${who(rec.account)}: ${describeChanges(b.changes)}.`;
      case 'terms-declined': return `${who(b.by)} declined a change for ${who(rec.account)}.`;
      case 'terms-withdrawn': return `${who(b.by)} withdrew a proposed change.`;
      case 'co-host': return b.account ? `${who(b.account)} was named co-host.` : 'The co-host was removed.';
      case 'successor': return `${who(rec.account)} named ${b.named === 1 ? 'a successor' : '2 successors'}.`;
      case 'album-share': return b.with.length ? `${who(rec.account)} shared an album with ${b.with.length === 1 ? '1 person' : b.with.length + ' people'}.` : `${who(rec.account)} stopped sharing an album.`;
      case 'host-view': return b.scope === 'file' ? `${who(b.viewer)} opened one of ${who(rec.account)}'s photos at full size.` : `${who(b.viewer)} opened ${who(rec.account)}'s photos to look.`;
      case 'takeout-receipt': return `${who(rec.account)} made a take-out: ${b.files} files, ${size(b.bytes)}.`;
      default: return rec.type;
    }
  }
  function recordList(statements) {
    return el('ul', { class: 'record' }, statements.map((r) => el('li', {}, el('span', { class: 'soft num', text: whenUtc(r.at) }), el('span', { text: describe(r) }))));
  }

  // ----- frame and router -------------------------------------------------

  function frame(active, ...content) {
    const items = [['photos', 'Photos', '▦'], ['albums', 'Albums', '▤'], ['account', 'Account', '☺'], ['box', 'Box', '◉']];
    if (S.me && S.me.role === 'host') items.push(['host', 'Host', '⌂']);
    const nav = S.me
      ? el('nav', { class: 'nav', 'aria-label': 'Main' }, items.map(([id, label, ico]) =>
        el('a', { href: `#/${id}`, 'aria-current': active === id ? 'page' : null }, el('span', { class: 'ico', 'aria-hidden': 'true', text: ico }), el('span', { text: label }))))
      : null;
    return el('div', {},
      el('header', { class: 'top' }, el('div', { class: 'top-in' },
        el('a', { class: 'brand', href: S.me ? '#/photos' : '#/' }, el('img', { src: '/icon.svg', alt: '' }), el('span', { text: S.box ? S.box.name : 'Photo Box' })),
        nav)),
      el('main', {}, ...content));
  }

  const ROUTES = [
    [/^#\/photos$/, () => screenPhotos()],
    [/^#\/albums$/, () => screenAlbums()],
    [/^#\/album\/(acct-[a-z2-7]{16})\/(alb-[a-z2-7]{16})$/, (o, a) => screenAlbum(o, a)],
    [/^#\/account$/, () => screenAccount()],
    [/^#\/box$/, () => screenBox()],
    [/^#\/host$/, () => screenHost()],
    [/^#\/look\/(acct-[a-z2-7]{16})$/, (a) => screenLook(a)],
  ];

  async function loadSession() {
    const s = await api('GET', '/pb/1/session');
    S.loaded = true;
    S.setup = s.setup_needed ? s : null;
    S.box = s.box || null;
    S.me = s.account || null;
    S.csrf = s.csrf || null;
    S.guarding = s.guarding || [];
    S.isCohost = !!s.is_cohost;
    S.home = s.home || null;
    S.people = null;
  }

  let renderSeq = 0;
  async function render() {
    const seq = ++renderSeq;
    closeOverlay();
    try {
      if (!S.loaded) await loadSession();
      const hash = location.hash || '';
      let view = null;
      if (S.setup) view = screenSetup;
      else if (hash.startsWith('#/join/')) view = () => screenJoin(decodeURIComponent(hash.slice(7)));
      else if (!S.me) view = screenSignin;
      else {
        for (const [rx, fn] of ROUTES) {
          const m = hash.match(rx);
          if (m) {
            view = () => fn(...m.slice(1));
            break;
          }
        }
        if (!view) {
          location.replace('#/photos');
          return render();
        }
        await peopleMap();
      }
      const node = await view();
      if (seq !== renderSeq) return;
      app.replaceChildren(node);
      const h1 = app.querySelector('h1');
      if (h1) {
        h1.tabIndex = -1;
        h1.focus({ preventScroll: true });
      }
    } catch (e) {
      if (seq !== renderSeq) return;
      app.replaceChildren(frame(null, el('div', { class: 'card centre' },
        el('h1', { text: 'Something went wrong' }), el('p', { text: e.message }),
        el('button', { class: 'btn', type: 'button', on: { click: () => { S.loaded = false; render(); } } }, 'Try again'))));
    }
  }
  window.addEventListener('hashchange', () => {
    window.scrollTo(0, 0);
    render();
  });

  // ----- setup, sign-in, join ----------------------------------------------------

  function screenSetup() {
    const s = S.setup;
    if (!s.local) {
      return frame(null, el('div', { class: 'card centre' }, el('h1', { text: 'Set up a Photo Box' }),
        el('p', { text: 'A Box is set up on the computer that will hold it. Open this page on that computer, at http://localhost:8791/.' })));
    }
    const freeGb = Math.floor((s.disk_free || 0) / 1e9);
    const suggest = Math.max(1, Math.min(Math.floor(freeGb / 2), 2000));
    const f = {
      box: el('input', { type: 'text', autocomplete: 'off', placeholder: 'The Martin family photos', maxlength: 60 }),
      name: el('input', { type: 'text', autocomplete: 'name', maxlength: 60 }),
      pass: el('input', { type: 'password', autocomplete: 'new-password' }),
      pass2: el('input', { type: 'password', autocomplete: 'new-password' }),
      storage: el('input', { type: 'number', min: '0.05', step: 'any', value: String(suggest), inputmode: 'decimal' }),
      own: el('input', { type: 'number', min: '0.01', step: 'any', value: String(Math.max(1, Math.floor(suggest * 0.1))), inputmode: 'decimal' }),
      disk: el('input', { type: 'date' }),
    };
    const kinds = [['family', 'A family', 'You hold photos for relatives and close friends.'], ['company', 'A company', 'After a legal review.'], ['community', 'A community group', 'After a legal review.'], ['municipality', 'A municipality', 'After a legal review.']];
    const kindInputs = kinds.map(([v, label, sub]) => el('label', { class: 'choice' + (v === 'family' ? '' : ' off') },
      el('input', { type: 'radio', name: 'kind', value: v, checked: v === 'family', disabled: v !== 'family' }), el('span', {}, label, el('small', { text: sub }))));
    const err = errorLine();
    const btn = el('button', { class: 'btn primary', type: 'submit' }, 'Set up the Box');
    const form = el('form', { class: 'stack', on: { submit: async (ev) => {
      ev.preventDefault();
      err.hidden = true;
      if (f.pass.value !== f.pass2.value) return showError(err, new Error('The two passphrases are not the same.'));
      busy(btn, true, 'Setting up');
      try {
        await api('POST', '/pb/1/setup', {
          box_name: f.box.value, host_name: f.name.value, passphrase: f.pass.value,
          storage_bytes: Math.round(parseFloat(f.storage.value) * 1e9), host_allotment_bytes: Math.round(parseFloat(f.own.value) * 1e9),
          host_kind: 'family', disk_installed_on: f.disk.value || null,
        });
        S.loaded = false;
        location.hash = '#/host';
        render();
      } catch (e) {
        showError(err, e);
        busy(btn, false);
      }
    } } },
      field('Name of the Box', f.box, 'Everyone you invite will see this name.'),
      field('Your name', f.name, 'You are the host. You also get your own archive.'),
      el('div', { class: 'pair' }, field('Passphrase', f.pass, 'At least 10 characters. Three ordinary words work well.'), field('The same passphrase again', f.pass2)),
      el('div', { class: 'pair' },
        field('Storage to give the Box, in GB', f.storage, `This disk has ${freeGb.toLocaleString('en-CA')} GB free. The Box promises at most 85 per cent of what you give it.`),
        field('Your own space, in GB', f.own, 'Counts toward what the Box promises.')),
      el('fieldset', { class: 'stack', style: { border: '0', padding: '0', margin: '0' } }, el('legend', { class: 'field', style: { fontWeight: '600', marginBottom: '6px' }, text: 'Who is hosting?' }), kindInputs),
      field('The date the storage disk was bought (if you know it)', f.disk, 'The Box reminds you when the disk is 5 years old.'),
      el('div', { class: 'note' }, 'Only this computer can reach the Box at first. When you start it with --home, phones and other computers on your home network reach it too, encrypted, after a one-time setup on each device.'),
      err, el('div', { class: 'row' }, btn));
    return frame(null, el('div', { class: 'centre' },
      el('div', { class: 'card welcome' },
        el('h1', { text: 'Set up a Photo Box on this computer' }),
        el('p', { class: 'lead', text: 'A Photo Box keeps your family\'s photos on a computer you own. You give each person their own space. Nothing is sent to an outside company.' }),
        el('div', { class: 'facts3' },
          el('div', { text: 'Each person gets a private archive and can take all of it with them at any time.' }),
          el('div', { text: 'Every decision is written down and signed, so nobody can change the rules alone.' }),
          el('div', { text: 'A check reads every file regularly and tells you if anything has changed.' })),
        form)));
  }

  function screenSignin() {
    const name = el('input', { type: 'text', autocomplete: 'username' });
    const pass = el('input', { type: 'password', autocomplete: 'current-password' });
    const err = errorLine();
    const btn = el('button', { class: 'btn primary', type: 'submit' }, 'Sign in');
    const form = el('form', { class: 'stack', on: { submit: async (ev) => {
      ev.preventDefault();
      err.hidden = true;
      busy(btn, true, 'Signing in');
      try {
        await api('POST', '/pb/1/session/signin', { name: name.value, passphrase: pass.value });
        S.loaded = false;
        location.hash = '#/photos';
        render();
      } catch (e) {
        showError(err, e);
        busy(btn, false);
      }
    } } }, field('Your name', name), field('Passphrase', pass), err, el('div', { class: 'row' }, btn));
    return frame(null, el('div', { class: 'centre' }, el('div', { class: 'card' },
      el('h1', { text: 'Sign in' }), el('p', { class: 'soft', text: S.box ? `to ${S.box.name}` : '' }), form,
      el('p', { class: 'soft small', style: { marginTop: '16px' }, text: 'New here? Ask the host for an invitation link. If you forgot your passphrase, ask the host to help.' }),
      el('p', { class: 'soft small' }, el('a', { href: '/pb/1/source', text: 'Source code of this Box' }), ' (free software, GNU AGPL 3.0)'))));
  }

  async function screenJoin(token) {
    let inv;
    try {
      inv = await api('POST', '/pb/1/session/invite', { token });
    } catch (e) {
      return frame(null, el('div', { class: 'card centre' }, el('h1', { text: 'This invitation cannot be used' }), el('p', { text: e.message }),
        el('a', { class: 'btn', href: '#/signin' }, 'Go to sign in')));
    }
    if (S.me) {
      return frame(null, el('div', { class: 'card centre' }, el('h1', { text: `You are signed in as ${S.me.name}` }),
        el('p', { text: 'To use this invitation for someone new, sign out first.' }),
        el('button', { class: 'btn primary', type: 'button', on: { click: async () => { await api('POST', '/pb/1/session/signout', {}); S.loaded = false; render(); } } }, 'Sign out')));
    }
    const child = inv.kind === 'child';
    const name = el('input', { type: 'text', value: inv.name, autocomplete: 'name', maxlength: 60 });
    const pass = el('input', { type: 'password', autocomplete: 'new-password' });
    const pass2 = el('input', { type: 'password', autocomplete: 'new-password' });
    const gpass = child ? el('input', { type: 'password', autocomplete: 'off' }) : null;
    const ok = el('input', { type: 'checkbox' });
    const err = errorLine();
    const btn = el('button', { class: 'btn primary', type: 'submit' }, child ? 'Accept and open the account' : 'Accept and join');
    const form = el('form', { class: 'stack', on: { submit: async (ev) => {
      ev.preventDefault();
      err.hidden = true;
      if (pass.value !== pass2.value) return showError(err, new Error('The two passphrases are not the same.'));
      if (!ok.checked) return showError(err, new Error('Tick the box to accept the terms.'));
      busy(btn, true, 'Joining');
      try {
        await api('POST', '/pb/1/session/join', { token, name: name.value, passphrase: pass.value, guardian_passphrase: gpass ? gpass.value : null, accept: true });
        S.loaded = false;
        history.replaceState(null, '', '#/photos');
        render();
      } catch (e) {
        showError(err, e);
        busy(btn, false);
      }
    } } },
      field(child ? 'The child\'s name' : 'Your name', name, 'This is the name you sign in with.'),
      el('div', { class: 'pair' }, field(child ? 'A passphrase for the child' : 'Choose a passphrase', pass, 'At least 10 characters. Three ordinary words work well.'), field('The same passphrase again', pass2)),
      child ? field(`${inv.guardian.name}'s passphrase`, gpass, `${inv.guardian.name} is the guardian and accepts the terms for the child.`) : null,
      el('label', { class: 'choice' }, ok, el('span', {}, child ? 'As guardian, I have read these terms and accept them for the child.' : 'I have read these terms and accept them.')),
      err, el('div', { class: 'row' }, btn));
    return frame(null, el('div', { class: 'centre' }, el('div', { class: 'card' },
      el('h1', { text: `${inv.host} has invited ${child ? 'a child' : 'you'} to ${inv.box.name}` }),
      el('p', { class: 'soft', text: `This invitation works once and lasts until ${dayUtc(inv.expires)}.` }),
      el('h2', { text: 'The terms' }), termsLines(inv.terms, inv.host, inv.guardian && inv.guardian.name),
      el('div', { style: { height: '12px' } }), form)));
  }

  // ----- tiles and the viewer ---------------------------------------------

  function tile(item, onOpen, picked) {
    const media = item.kind === 'image' || item.kind === 'video';
    const label = `${item.kind === 'video' ? 'Video' : media ? 'Photo' : 'File'}${item.title ? ': ' + item.title : ''}, ${takenText(item.taken)}`;
    const b = el('button', { class: 'tile' + (media ? '' : ' file'), type: 'button', 'aria-label': label, title: item.title || null });
    if (media) b.append(el('img', { src: copyUrl(item, 't'), alt: '', loading: 'lazy', decoding: 'async' }));
    else b.append(item.name || 'File');
    if (item.kind === 'video') b.append(el('span', { class: 'tag', text: '▶ ' + dur(item.duration_ms) }));
    if (picked) {
      b.append(el('span', { class: 'pick', 'aria-hidden': 'true' }));
      const on = picked.has(item.hash);
      b.classList.toggle('on', on);
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
    }
    b.addEventListener('click', () => onOpen(item, b));
    return b;
  }

  function grouped(items, open, picked) {
    const out = [];
    let month = null;
    let grid = null;
    for (const it of items) {
      const m = (it.taken || '').slice(0, 7) || 'unknown';
      if (m !== month) {
        month = m;
        out.push(el('div', { class: 'month' }, el('h2', { text: monthLabel(m) })));
        grid = el('div', { class: 'grid' });
        out.push(grid);
      }
      grid.append(tile(it, open, picked));
    }
    return out;
  }

  let keyHandler = null;
  function closeOverlay() {
    overlay.hidden = true;
    overlay.className = '';
    overlay.replaceChildren();
    document.body.style.overflow = '';
    if (keyHandler) document.removeEventListener('keydown', keyHandler);
    keyHandler = null;
  }

  function openViewer(items, index, ctx) {
    ctx = ctx || {};
    let i = index;
    overlay.className = '';
    overlay.hidden = false;
    document.body.style.overflow = 'hidden';
    let albumsCache = null;
    async function show() {
      const it = items[i];
      const mine = S.me && it.owner === S.me.id;
      const close = el('button', { class: 'vbtn', type: 'button', 'aria-label': 'Close', on: { click: () => { closeOverlay(); if (ctx.onClose) ctx.onClose(); } } }, '✕');
      const bar = el('div', { class: 'vbar' }, close,
        el('div', { class: 'grow' }, el('div', { class: 't', text: it.title || takenText(it.taken) }), el('div', { class: 's', text: `${it.title ? takenText(it.taken) + ' · ' : ''}${i + 1} of ${items.length}` })));
      let media;
      if (it.kind === 'video') {
        media = el('video', { controls: true, playsinline: true, preload: 'metadata', poster: copyUrl(it, 'v'), src: copyUrl(it, 'video') });
      } else if (it.kind === 'image') {
        media = el('img', { src: copyUrl(it, 'v'), alt: it.title || 'Photo' });
      } else {
        media = el('div', { class: 'soft', style: { padding: '20px' }, text: 'This file has no viewing copy. Download the original to open it.' });
      }
      const prev = el('button', { class: 'vbtn prev', type: 'button', 'aria-label': 'Previous', disabled: i === 0, on: { click: () => step(-1) } }, '‹');
      const next = el('button', { class: 'vbtn next', type: 'button', 'aria-label': 'Next', disabled: i === items.length - 1, on: { click: () => step(1) } }, '›');
      const stage = el('div', { class: 'vstage' }, media, prev, next);
      let touchX = null;
      stage.addEventListener('touchstart', (e) => { touchX = e.touches[0].clientX; }, { passive: true });
      stage.addEventListener('touchend', (e) => {
        if (touchX == null) return;
        const dx = e.changedTouches[0].clientX - touchX;
        touchX = null;
        if (Math.abs(dx) > 60) step(dx < 0 ? 1 : -1);
      });
      const panel = el('div', { class: 'vpanel' });
      if (mine) {
        const title = el('input', { type: 'text', value: it.title || '', maxlength: 120, placeholder: 'A title' });
        const caption = el('textarea', { maxlength: 2000, placeholder: 'Who is in it, where, what happened' });
        caption.value = it.caption || '';
        const save = el('button', { class: 'btn primary small', type: 'button', on: { click: async () => {
          busy(save, true, 'Saving');
          try {
            const r = await api('POST', '/pb/1/photos/notes', { hash: it.hash, title: title.value, caption: caption.value });
            it.title = r.note.title;
            it.caption = r.note.caption;
            toast('Saved');
            show();
          } catch (e) { toast(e.message); busy(save, false); }
        } } }, 'Save');
        const albumSel = el('select', {}, el('option', { value: '', text: 'Add to an album' }));
        const addBtn = el('button', { class: 'btn small', type: 'button', on: { click: async () => {
          if (!albumSel.value) return;
          try {
            await api('POST', `/pb/1/photos/albums/${albumSel.value}`, { add: [it.hash] });
            toast('Added to the album');
          } catch (e) { toast(e.message); }
        } } }, 'Add');
        (async () => {
          if (!albumsCache) albumsCache = (await api('GET', '/pb/1/photos/albums')).mine;
          for (const a of albumsCache) albumSel.append(el('option', { value: a.id, text: a.title }));
        })().catch(() => {});
        const hide = el('button', { class: 'btn small', type: 'button', on: { click: async () => {
          try {
            await api('POST', '/pb/1/photos/notes', { hash: it.hash, hidden: !it.hidden });
            it.hidden = !it.hidden;
            toast(it.hidden ? 'Hidden from your timeline. It stays in your archive.' : 'Back in your timeline');
            if (ctx.onChange) ctx.onChange();
            show();
          } catch (e) { toast(e.message); }
        } } }, it.hidden ? 'Show in timeline' : 'Hide from timeline');
        const removeBtn = ctx.album ? el('button', { class: 'btn small', type: 'button', on: { click: async () => {
          try {
            await api('POST', `/pb/1/photos/albums/${ctx.album}`, { remove: [it.hash] });
            toast('Removed from the album. It stays in your timeline.');
            closeOverlay();
            render();
          } catch (e) { toast(e.message); }
        } } }, 'Remove from this album') : null;
        panel.append(el('div', { class: 'vgrid' },
          el('div', { class: 'stack' }, field('Title', title), field('Caption', caption), el('div', { class: 'row' }, save)),
          el('div', { class: 'stack' },
            el('div', { class: 'row' }, albumSel, addBtn),
            el('div', { class: 'row' }, hide, removeBtn, el('a', { class: 'btn small', href: `/pb/1/archive/files/${it.hash}/original`, download: '' }, 'Download the original')),
            el('p', { class: 'soft small' }, `${it.name || ''} · ${size(it.bytes)}${it.width ? ` · ${it.width} by ${it.height}` : ''}`),
            it.has_gps ? el('p', { class: 'soft small', text: 'The original holds the place it was taken. Viewing copies and anything shared never show it.' }) : null)));
      } else {
        panel.append(el('div', { class: 'stack' },
          it.caption ? el('p', { text: it.caption }) : el('p', { class: 'soft', text: 'No caption.' }),
          ctx.watched ? el('p', { class: 'soft small', text: 'Opening a photo at full size is written to the record the owner can read.' }) : null));
      }
      overlay.replaceChildren(bar, stage, panel);
      close.focus();
    }
    function step(d) {
      const n = i + d;
      if (n < 0 || n >= items.length) return;
      i = n;
      show();
    }
    keyHandler = (e) => {
      if (e.target && /INPUT|TEXTAREA|SELECT/.test(e.target.tagName)) return;
      if (e.key === 'Escape') { closeOverlay(); if (ctx.onClose) ctx.onClose(); }
      else if (e.key === 'ArrowLeft') step(-1);
      else if (e.key === 'ArrowRight') step(1);
    };
    document.addEventListener('keydown', keyHandler);
    show();
  }

  function sheet(title, body, actions) {
    overlay.className = 'sheet';
    overlay.hidden = false;
    document.body.style.overflow = 'hidden';
    const close = el('button', { class: 'btn quiet', type: 'button', on: { click: closeOverlay } }, 'Close');
    overlay.replaceChildren(el('div', { class: 'sheet-card', role: 'dialog', 'aria-modal': 'true', 'aria-label': title },
      el('div', { class: 'sh' }, el('h2', { style: { margin: '0', flex: '1' }, text: title }), close),
      el('div', { class: 'sb' }, body), el('div', { class: 'sf' }, actions)));
    keyHandler = (e) => { if (e.key === 'Escape') closeOverlay(); };
    document.addEventListener('keydown', keyHandler);
  }

  // ----- uploads ------------------------------------------------------------------

  function uploadBox() {
    if (!Up.box) Up.box = el('div', { class: 'card', hidden: true });
    return Up.box;
  }
  function drawUploads() {
    const box = uploadBox();
    if (!Up.items.length) {
      box.hidden = true;
      return;
    }
    box.hidden = false;
    const done = Up.items.filter((u) => u.state === 'done' || u.state === 'duplicate').length;
    const head = el('div', { class: 'row', style: { marginBottom: '10px' } }, el('h2', { style: { margin: '0', flex: '1' }, text: `Uploading: ${done} of ${Up.items.length} stored` }),
      Up.active === 0 ? el('button', { class: 'btn quiet small', type: 'button', on: { click: () => { Up.items = []; drawUploads(); } } }, 'Clear') : null);
    const words = { waiting: 'Waiting', sending: 'Sending', checking: 'Checking', done: 'Stored and checked', duplicate: 'Already in your archive', refused: '', failed: '' };
    box.replaceChildren(head, el('div', { class: 'uploads' }, Up.items.map((u) => el('div', { class: 'up ' + u.state },
      el('span', { class: 'name', text: u.file.name }),
      el('span', { class: 'state small', text: u.error || words[u.state] }),
      el('div', { class: 'meter' }, el('i', { style: { width: ((u.sent / Math.max(1, u.file.size)) * 100).toFixed(1) + '%' } }))))));
  }
  function addFiles(files) {
    for (const f of files) Up.items.push({ file: f, sent: 0, state: 'waiting', error: null });
    drawUploads();
    pump();
  }
  function pump() {
    while (Up.active < 2) {
      const next = Up.items.find((u) => u.state === 'waiting');
      if (!next) break;
      Up.active++;
      sendOne(next).finally(() => {
        Up.active--;
        drawUploads();
        if (!Up.items.some((u) => u.state === 'waiting' || u.state === 'sending' || u.state === 'checking')) {
          const stored = Up.items.filter((u) => u.state === 'done').length;
          toast(stored ? `${stored} stored and checked` : 'Nothing new was added');
          if ((location.hash || '#/photos') === '#/photos') render();
        } else pump();
      });
    }
  }
  async function sendOne(u) {
    u.state = 'sending';
    drawUploads();
    try {
      const f = u.file;
      const start = await api('POST', '/pb/1/archive/uploads', { name: f.name, size: f.size, modified: f.lastModified || null });
      const id = start.upload;
      const piece = Math.min(start.piece_max, 4 * 1024 * 1024);
      let off = 0;
      let tries = 0;
      while (off < f.size) {
        try {
          const r = await api('PUT', `/pb/1/archive/uploads/${id}?offset=${off}`, f.slice(off, off + piece));
          off = r.received;
          tries = 0;
        } catch (e) {
          if (e.status === 404 || e.status === 413 || ++tries > 5) throw e;
          await sleep(1000 * tries);
          off = (await api('GET', `/pb/1/archive/uploads/${id}`)).received;
        }
        u.sent = off;
        drawUploads();
      }
      u.state = 'checking';
      drawUploads();
      const done = await api('POST', `/pb/1/archive/uploads/${id}/finish`, {});
      u.state = done.duplicate ? 'duplicate' : 'done';
    } catch (e) {
      u.state = e.status === 413 ? 'refused' : 'failed';
      u.error = e.message;
    }
  }

  // ----- photos ---------------------------------------------------------------------

  async function screenPhotos() {
    const [tl, use] = await Promise.all([
      api('GET', '/pb/1/photos/timeline?limit=300' + (P.hidden ? '&hidden=1' : '')),
      api('GET', '/pb/1/archive/usage'),
    ]);
    const items = tl.items.slice();
    const input = el('input', { type: 'file', multiple: true, accept: 'image/*,video/*', hidden: true, id: 'pick-files',
      on: { change: () => { if (input.files.length) addFiles(Array.from(input.files)); input.value = ''; } } });
    const addBtn = el('button', { class: 'btn primary', type: 'button', on: { click: () => input.click() } }, 'Add photos and videos');
    const selBtn = items.length ? el('button', { class: 'btn', type: 'button', on: { click: () => { P.select = !P.select; P.picked.clear(); render(); } } }, P.select ? 'Done' : 'Select') : null;
    const body = el('div', {});
    const open = (item, node) => {
      if (P.select) {
        if (P.picked.has(item.hash)) P.picked.delete(item.hash);
        else P.picked.add(item.hash);
        node.classList.toggle('on');
        node.setAttribute('aria-pressed', P.picked.has(item.hash) ? 'true' : 'false');
        drawBar();
        return;
      }
      openViewer(items, items.indexOf(item), { onChange: () => {}, onClose: () => render() });
    };
    const bar = el('div', { class: 'actionbar', hidden: true });
    async function drawBar() {
      if (!P.select) return;
      bar.hidden = false;
      const n = P.picked.size;
      const albumSel = el('select', { style: { width: 'auto' } }, el('option', { value: '', text: 'Choose an album' }));
      const albums = (await api('GET', '/pb/1/photos/albums')).mine;
      for (const a of albums) albumSel.append(el('option', { value: a.id, text: a.title }));
      bar.replaceChildren(el('b', { text: `${n} chosen` }), albumSel,
        el('button', { class: 'btn small primary', type: 'button', disabled: !n, on: { click: async () => {
          if (!albumSel.value) return toast(albums.length ? 'Choose an album first' : 'Make an album first, under Albums');
          await api('POST', `/pb/1/photos/albums/${albumSel.value}`, { add: Array.from(P.picked) });
          toast(`Added ${n} to the album`);
          P.select = false;
          P.picked.clear();
          render();
        } } }, 'Add to album'),
        el('button', { class: 'btn small', type: 'button', disabled: !n, on: { click: async () => {
          for (const h of P.picked) await api('POST', '/pb/1/photos/notes', { hash: h, hidden: !P.hidden });
          toast(P.hidden ? 'Back in your timeline' : 'Hidden from your timeline. They stay in your archive.');
          P.select = false;
          P.picked.clear();
          render();
        } } }, P.hidden ? 'Show in timeline' : 'Hide'),
        el('button', { class: 'btn small quiet', type: 'button', on: { click: () => { P.select = false; P.picked.clear(); render(); } } }, 'Cancel'));
    }
    if (!items.length) {
      body.append(el('div', { class: 'card empty' },
        el('div', { class: 'big', text: P.hidden ? 'No hidden photos' : 'Add your first photos' }),
        P.hidden ? null : el('p', { class: 'soft', text: `They are kept on the host's computer, in ${S.box.name}. Nobody else can see them unless you share an album, or your terms let the host look.` }),
        P.hidden ? null : el('div', { class: 'row', style: { justifyContent: 'center' } }, el('button', { class: 'btn primary', type: 'button', on: { click: () => input.click() } }, 'Add photos and videos'))));
    } else {
      body.append(...grouped(items, open, P.select ? P.picked : null));
    }
    if (tl.next) {
      let cursor = tl.next;
      const more = el('button', { class: 'btn', type: 'button', on: { click: async () => {
        busy(more, true, 'Loading');
        const page = await api('GET', `/pb/1/photos/timeline?limit=300&before=${encodeURIComponent(cursor)}` + (P.hidden ? '&hidden=1' : ''));
        items.push(...page.items);
        body.replaceChildren(...grouped(items, open, P.select ? P.picked : null));
        cursor = page.next;
        if (cursor) { busy(more, false); body.append(more); }
      } } }, 'Show more');
      body.append(el('div', { class: 'row', style: { justifyContent: 'center', marginTop: '16px' } }, more));
    }
    drawUploads();
    if (P.select) drawBar();
    const left = use.allotment - use.used;
    return frame('photos',
      el('div', { class: 'head' },
        el('div', { class: 'grow' }, el('h1', { text: P.hidden ? 'Hidden photos' : 'Photos' }),
          el('div', { class: 'meta' }, `${use.files} files · ${size(use.used)} of ${size(use.allotment)} used · ${size(left)} left`),
          el('div', { style: { maxWidth: '320px', marginTop: '6px' } }, meter(use.used, use.allotment))),
        el('div', { class: 'row' }, P.hidden ? null : addBtn, selBtn, input)),
      uploadBox(), body, bar,
      el('p', { class: 'soft small', style: { marginTop: '24px' } },
        el('a', { href: '#/photos', on: { click: (e) => { e.preventDefault(); P.hidden = !P.hidden; P.select = false; P.picked.clear(); render(); } } },
          P.hidden ? 'Back to your timeline' : 'See photos you hid')));
  }

  // ----- albums --------------------------------------------------------------------

  function albumCard(a, mine) {
    const cover = a.cover ? el('img', { src: copyUrl({ owner: a.owner, hash: a.cover }, 't'), alt: '', loading: 'lazy' }) : el('span', { text: 'Empty' });
    const sub = mine
      ? (a.shared_with && a.shared_with.length ? `Shared with ${a.shared_with.map(nameOf).join(', ')}` : 'Only you')
      : `From ${a.owner_name}`;
    return el('a', { class: 'album', href: `#/album/${a.owner}/${a.id}` }, el('div', { class: 'cover' }, cover),
      el('div', { class: 'txt' }, el('b', { text: a.title }), el('span', { class: 'soft small', text: `${a.count} ${a.count === 1 ? 'item' : 'items'} · ${sub}` })));
  }

  async function screenAlbums() {
    const a = await api('GET', '/pb/1/photos/albums');
    const name = el('input', { type: 'text', maxlength: 80, placeholder: 'Summer at the lake' });
    const err = errorLine();
    const form = el('form', { class: 'inline-form stack', hidden: true, on: { submit: async (ev) => {
      ev.preventDefault();
      try {
        const made = await api('POST', '/pb/1/photos/albums', { title: name.value });
        go(`#/album/${made.owner}/${made.id}`);
      } catch (e) { showError(err, e); }
    } } }, field('Name of the album', name), err, el('div', { class: 'row' }, el('button', { class: 'btn primary', type: 'submit' }, 'Make the album')));
    const newBtn = el('button', { class: 'btn primary', type: 'button', on: { click: () => { form.hidden = false; name.focus(); } } }, 'New album');
    return frame('albums',
      el('div', { class: 'head' }, el('div', { class: 'grow' }, el('h1', { text: 'Albums' }), el('div', { class: 'meta', text: 'Put photos together, and share an album with people in this Box.' })), newBtn),
      form,
      el('h2', { style: { marginTop: '18px' }, text: 'Your albums' }),
      a.mine.length ? el('div', { class: 'albums' }, a.mine.map((x) => albumCard(x, true))) : el('p', { class: 'soft', text: 'You have no albums yet. Make one, then add photos to it.' }),
      el('h2', { style: { marginTop: '28px' }, text: 'Shared with you' }),
      a.shared.length ? el('div', { class: 'albums' }, a.shared.map((x) => albumCard(x, false))) : el('p', { class: 'soft', text: 'Nobody has shared an album with you yet.' }));
  }

  async function screenAlbum(owner, id) {
    const d = await api('GET', `/pb/1/photos/albums/${owner}/${id}`);
    const mine = d.access === 'owner';
    const alb = d.album;
    const items = d.items;
    const open = (item) => openViewer(items, items.indexOf(item), { album: mine ? id : null, watched: d.access === 'view' });
    const actions = [];
    const extra = el('div', {});
    if (mine) {
      actions.push(el('button', { class: 'btn primary', type: 'button', on: { click: () => pickInto(id) } }, 'Add photos'));
      actions.push(el('button', { class: 'btn', type: 'button', on: { click: () => shareSheet(alb) } }, 'Share'));
      actions.push(el('button', { class: 'btn quiet', type: 'button', on: { click: () => {
        const t = el('input', { type: 'text', value: alb.title, maxlength: 80 });
        const err = errorLine();
        extra.replaceChildren(el('form', { class: 'inline-form stack', on: { submit: async (ev) => {
          ev.preventDefault();
          try { await api('POST', `/pb/1/photos/albums/${id}`, { title: t.value }); render(); } catch (e) { showError(err, e); }
        } } }, field('New name', t), err, el('div', { class: 'row' }, el('button', { class: 'btn primary', type: 'submit' }, 'Rename'))));
        t.focus();
      } } }, 'Rename'));
      actions.push(el('button', { class: 'btn quiet danger', type: 'button', on: { click: () => {
        extra.replaceChildren(el('div', { class: 'note warn' }, el('p', { text: 'Delete this album? The photos stay in your timeline and your archive. Only the album goes.' }),
          el('div', { class: 'row' },
            el('button', { class: 'btn danger', type: 'button', on: { click: async () => { await api('DELETE', `/pb/1/photos/albums/${id}`); go('#/albums'); } } }, 'Delete the album'),
            el('button', { class: 'btn quiet', type: 'button', on: { click: () => extra.replaceChildren() } }, 'Keep it'))));
      } } }, 'Delete'));
    }
    const sub = mine
      ? (alb.shared_with.length ? `Shared with ${alb.shared_with.map(nameOf).join(', ')}. They see viewing copies, never your originals or where a photo was taken.` : 'Only you can see this album.')
      : `Shared with you by ${alb.owner_name}.`;
    return frame('albums',
      el('p', { class: 'small' }, el('a', { href: '#/albums', text: '‹ Albums' })),
      el('div', { class: 'head' }, el('div', { class: 'grow' }, el('h1', { text: alb.title }), el('div', { class: 'meta', text: `${items.length} ${items.length === 1 ? 'item' : 'items'} · ${sub}` })), el('div', { class: 'row' }, actions)),
      extra,
      items.length ? el('div', { class: 'grid' }, items.map((it) => tile(it, open))) : el('div', { class: 'card empty' }, el('div', { class: 'big', text: 'This album is empty' }),
        mine ? el('div', { class: 'row', style: { justifyContent: 'center' } }, el('button', { class: 'btn primary', type: 'button', on: { click: () => pickInto(id) } }, 'Add photos')) : null));
  }

  async function pickInto(albumId) {
    const tl = await api('GET', '/pb/1/photos/timeline?limit=1000');
    const picked = new Set();
    const count = el('span', { class: 'soft', text: 'None chosen' });
    const grid = el('div', { class: 'grid' }, tl.items.map((it) => tile(it, (item, node) => {
      if (picked.has(item.hash)) picked.delete(item.hash);
      else picked.add(item.hash);
      node.classList.toggle('on');
      count.textContent = `${picked.size} chosen`;
    }, picked)));
    const add = el('button', { class: 'btn primary', type: 'button', on: { click: async () => {
      if (!picked.size) return;
      await api('POST', `/pb/1/photos/albums/${albumId}`, { add: Array.from(picked) });
      closeOverlay();
      toast(`Added ${picked.size}`);
      render();
    } } }, 'Add to the album');
    sheet('Choose photos', tl.items.length ? grid : el('p', { class: 'soft', text: 'Your timeline is empty. Add photos first.' }), [count, add]);
  }

  function shareSheet(alb) {
    const others = Object.values(S.people).filter((p) => p.id !== S.me.id);
    const boxes = others.map((p) => {
      const c = el('input', { type: 'checkbox', value: p.id, checked: alb.shared_with.includes(p.id) });
      return { c, node: el('label', { class: 'choice' }, c, el('span', {}, p.name, p.kind === 'child' ? el('small', { text: 'A child' }) : null)) };
    });
    const err = errorLine();
    const save = el('button', { class: 'btn primary', type: 'button', on: { click: async () => {
      try {
        await api('POST', `/pb/1/photos/albums/${alb.id}/share`, { with: boxes.filter((b) => b.c.checked).map((b) => b.c.value) });
        closeOverlay();
        toast('Sharing saved');
        render();
      } catch (e) { showError(err, e); }
    } } }, 'Save');
    sheet(`Share "${alb.title}"`, el('div', { class: 'stack' },
      el('p', { class: 'soft', text: 'The people you choose see viewing copies of the photos in this album. They cannot download your originals, and they never see where a photo was taken. You can stop sharing at any time.' }),
      others.length ? boxes.map((b) => b.node) : el('p', { text: 'Nobody else has an account in this Box yet.' }), err), [save]);
  }

  // ----- account --------------------------------------------------------------------

  async function screenAccount() {
    const [t, looked, succ, rec, albums] = await Promise.all([
      api('GET', '/pb/1/terms'), api('GET', '/pb/1/view/looked'), api('GET', '/pb/1/archive/successor'),
      api('GET', '/pb/1/terms/statements'), api('GET', '/pb/1/photos/albums'),
    ]);
    const me = S.me;
    const isHost = me.role === 'host';
    const hostName = t.host ? t.host.name : 'The host';
    const r = t.readiness;
    const recent = r.last_takeout && (Date.now() - new Date(r.last_takeout).getTime()) < 365 * 86400000;

    // readiness and the one next step
    const isChild = me.kind === 'child';
    const guardianName = t.guardian ? t.guardian.name : 'your guardian';
    let nextBtn;
    if (isChild) {
      if (!recent) nextBtn = el('button', { class: 'btn primary', type: 'button', on: { click: () => document.getElementById('takeout').scrollIntoView({ behavior: 'smooth' }) } }, 'Make a take-out');
    } else if (!r.successor_named) nextBtn = el('a', { class: 'btn primary', href: '#/account', on: { click: (e) => { e.preventDefault(); document.getElementById('successor').scrollIntoView({ behavior: 'smooth' }); } } }, 'Name a successor');
    else if (!recent) nextBtn = el('button', { class: 'btn primary', type: 'button', on: { click: () => document.getElementById('takeout').scrollIntoView({ behavior: 'smooth' }) } }, 'Make a take-out');
    const ready = el('section', { class: 'card next' },
      el('h2', { text: 'Your archive' }),
      el('div', { class: 'legend', style: { marginTop: '0' } }, el('span', {}, el('b', { text: size(t.used) }), ` of ${size(t.terms.allotment_bytes)} used`), el('span', {}, el('b', { text: String(t.files) }), ' files'), el('span', {}, 'Account: ', el('b', { text: 'open' }))),
      el('div', { style: { margin: '8px 0 12px' } }, meter(t.used, t.terms.allotment_bytes)),
      el('div', { class: 'check' + (r.successor_named ? ' done' : '') }, el('span', { class: 'mark', text: r.successor_named ? '✓' : '○' }),
        el('span', { text: r.successor_named ? 'A successor is named.' : isChild ? `No successor yet. ${guardianName}, your guardian, names one.` : 'No successor yet. Name who should receive your photos.' })),
      el('div', { class: 'check' + (recent ? ' done' : '') }, el('span', { class: 'mark', text: recent ? '✓' : '○' }), el('span', { text: r.last_takeout ? `Last take-out: ${dayUtc(r.last_takeout)}.` : 'No take-out yet. Keep a copy of your archive at home.' })),
      nextBtn ? el('div', { class: 'row', style: { marginTop: '10px' } }, nextBtn) : el('p', { class: 'soft', style: { marginTop: '10px' }, text: 'All set. Make a new take-out from time to time.' }));

    // proposals waiting
    const props = t.proposals.length ? el('section', { class: 'card' }, el('h2', { text: 'Changes waiting' }),
      t.proposals.map((p) => el('div', { class: 'note' + (p.you_answer ? ' warn' : '') },
        el('p', {}, `${p.by_name} proposed for ${p.account === me.id ? 'your account' : p.account_name + '\'s account'}: ${describeChanges(p.changes)}.`),
        p.you_answer ? el('div', { class: 'row' },
          el('button', { class: 'btn primary small', type: 'button', on: { click: async () => { await answer(p.id, 'accept'); } } }, 'Accept'),
          el('button', { class: 'btn small', type: 'button', on: { click: async () => { await answer(p.id, 'decline'); } } }, 'Decline'))
          : el('div', { class: 'row' }, el('span', { class: 'soft small', text: 'Waiting for the other side.' }),
            p.you_proposed ? el('button', { class: 'btn small quiet', type: 'button', on: { click: async () => { await answer(p.id, 'withdraw'); } } }, 'Withdraw') : null)))) : null;

    // take-out
    const outArea = el('div', {});
    const outBtn = el('button', { class: 'btn primary', type: 'button', on: { click: () => startTakeout(me.id, outArea, outBtn) } }, 'Make a take-out');
    if (T.job && T.job.account === me.id) followTakeout(outArea, outBtn);
    const takeout = el('section', { class: 'card', id: 'takeout' }, el('h2', { text: 'Take-out' }),
      el('p', { text: 'A take-out is a complete copy of your archive in one file: every original, your albums and captions, and the signed record of your account. It opens on any computer, with no Photo Box needed.' }),
      el('p', { class: 'soft small', text: 'Keep it somewhere other than this Box, for example on a USB drive at home.' }),
      el('div', { class: 'row' }, outBtn), outArea);

    // successor (a guardian names it for a child)
    const successor = isChild
      ? el('section', { class: 'card', id: 'successor' }, el('h2', { text: 'Successor' }),
        el('p', { text: `${guardianName}, your guardian, names who would receive your photos. Once the account becomes your own${t.terms.child && t.terms.child.handover_on ? ' on ' + dateText(t.terms.child.handover_on) : ''}, you choose.` }))
      : successorCard(succ.successor, albums.mine, me.id, 'your');

    // terms and asking for a change
    const askErr = errorLine();
    const askSpace = el('input', { type: 'number', min: '0.001', step: 'any', value: gbValue(t.terms.allotment_bytes), inputmode: 'decimal' });
    const askView = el('input', { type: 'checkbox', checked: t.terms.host_may_view });
    const askForm = el('form', { class: 'inline-form stack', hidden: true, on: { submit: async (ev) => {
      ev.preventDefault();
      const changes = {};
      const bytes = Math.round(parseFloat(askSpace.value) * 1e9);
      if (bytes !== t.terms.allotment_bytes) changes.allotment_bytes = bytes;
      if (!isHost && askView.checked !== t.terms.host_may_view) changes.host_may_view = askView.checked;
      if (!Object.keys(changes).length) return showError(askErr, new Error('Nothing is different from your terms now.'));
      try {
        const res = await api('POST', '/pb/1/terms/proposals', { changes });
        toast(res.status === 'accepted' ? 'Changed' : 'Sent. It waits for the other side to accept.');
        render();
      } catch (e) { showError(askErr, e); }
    } } },
      field('Space, in GB', askSpace),
      isHost ? null : el('label', { class: 'choice' }, askView, el('span', {}, `${hostName} may look at my photos`, el('small', { text: 'Every visit is recorded and shows under Who has looked.' }))),
      askErr, el('div', { class: 'row' }, el('button', { class: 'btn primary', type: 'submit' }, isHost ? 'Change' : 'Propose the change')));
    const terms = el('section', { class: 'card' }, el('h2', { text: 'Your terms' }),
      termsLines(t.terms, isHost ? 'The host' : hostName, t.guardian && t.guardian.name),
      me.kind === 'child' ? null : el('div', { class: 'row', style: { marginTop: '10px' } }, el('button', { class: 'btn', type: 'button', on: { click: () => { askForm.hidden = !askForm.hidden; } } }, isHost ? 'Change your space' : 'Ask for a change')),
      askForm);

    // who has looked
    const lookedCard = el('section', { class: 'card' }, el('h2', { text: 'Who has looked' }),
      looked.views.length
        ? el('ul', { class: 'record' }, looked.views.map((v) => el('li', {}, el('span', { class: 'soft num', text: whenUtc(v.at) }),
          el('span', { text: `${v.viewer_name}${v.role === 'guardian' ? ' (guardian)' : ' (host)'} ${v.scope === 'file' ? 'opened one photo at full size' : 'opened your photos to look'}.` }))))
        : el('p', { class: 'soft', text: t.terms.host_may_view ? 'Nobody has looked at your photos.' : 'Nobody has looked. Your terms do not let the host look.' }));

    // children
    const kids = t.children.map((c) => childCard(c));

    // security
    const child = isChild;
    const security = el('section', { class: 'card' }, el('h2', { text: 'Security' }),
      el('div', { class: 'switch disabled', role: 'switch', 'aria-checked': 'false', 'aria-disabled': 'true', 'aria-label': 'Turn on all security' },
        el('span', { class: 'knob', 'aria-hidden': 'true' }),
        el('div', {}, el('b', { text: 'Turn on all security' }),
          el('p', { class: 'soft small', style: { margin: '4px 0 0' }, text: child
            ? `A child's account stays open${t.terms.child && t.terms.child.handover_on ? ' until ' + dateText(t.terms.child.handover_on) : ''}, so ${t.guardian ? t.guardian.name : 'the guardian'} can help. ${t.guardian ? t.guardian.name : 'The guardian'} holds this account.`
            : 'Arrives with sealed accounts in the next version. When it does, this switch seals every photo on your own device before it reaches the Box, so nobody else, including the host, can open them. You will print a recovery sheet, and your successor and the host will each hold a share of the key.' }))));

    const record = el('section', { class: 'card' }, el('details', {}, el('summary', { text: `The signed record of your account (${rec.statements.length})` }),
      el('p', { class: 'soft small', text: 'Every decision about your account, signed by the Box. A copy goes into every take-out.' }), recordList(rec.statements)));

    const signout = el('button', { class: 'btn', type: 'button', on: { click: async () => {
      await api('POST', '/pb/1/session/signout', {});
      S.loaded = false;
      S.views = {};
      location.hash = '#/signin';
    } } }, 'Sign out');

    return frame('account',
      el('div', { class: 'head' }, el('div', { class: 'grow' }, el('h1', { text: me.name }), el('div', { class: 'meta', text: `${isHost ? 'Host' : child ? 'Child\'s account' : 'Account holder'} in ${S.box.name}` })), signout),
      ready, props, el('div', { class: 'cols' }, takeout, successor), kids, el('div', { class: 'cols' }, terms, el('div', {}, lookedCard, security)), record);
  }

  async function answer(id, action) {
    try {
      const r = await api('POST', `/pb/1/terms/proposals/${id}/${action}`, {});
      toast({ accepted: 'Accepted. The new terms apply now.', declined: 'Declined', withdrawn: 'Withdrawn' }[r.status] || 'Done');
      render();
    } catch (e) { toast(e.message); }
  }

  function successorCard(current, albums, accountId, whose) {
    const cur = current || { successors: [], wish: 'all', albums: [] };
    const s1 = cur.successors[0] || {};
    const s2 = cur.successors[1] || {};
    const n1 = el('input', { type: 'text', value: s1.name || '', maxlength: 80 });
    const r1 = el('input', { type: 'text', value: s1.reach || '', maxlength: 200, placeholder: 'Phone, email or address' });
    const n2 = el('input', { type: 'text', value: s2.name || '', maxlength: 80 });
    const r2 = el('input', { type: 'text', value: s2.reach || '', maxlength: 200 });
    const wishes = [['all', 'Pass on everything'], ['albums', 'Pass on chosen albums only'], ['delete', 'Delete my archive']];
    const radios = wishes.map(([v, label]) => el('label', { class: 'choice' }, el('input', { type: 'radio', name: 'wish-' + accountId, value: v, checked: cur.wish === v }), el('span', { text: label })));
    const albumBoxes = albums.map((a) => el('label', { class: 'choice' }, el('input', { type: 'checkbox', value: a.id, checked: (cur.albums || []).includes(a.id) }), el('span', { text: a.title })));
    const albumWrap = el('div', { class: 'stack', hidden: cur.wish !== 'albums' }, albums.length ? albumBoxes : el('p', { class: 'soft small', text: 'There are no albums yet.' }));
    radios.forEach((r) => r.querySelector('input').addEventListener('change', (e) => { albumWrap.hidden = e.target.value !== 'albums'; }));
    const err = errorLine();
    const form = el('form', { class: 'stack', on: { submit: async (ev) => {
      ev.preventDefault();
      const people = [{ name: n1.value, reach: r1.value }];
      if (n2.value.trim()) people.push({ name: n2.value, reach: r2.value });
      const wish = radios.map((r) => r.querySelector('input')).find((i) => i.checked);
      try {
        await api('POST', '/pb/1/archive/successor', { account: accountId, successors: people, wish: wish ? wish.value : null,
          albums: albumBoxes.map((b) => b.querySelector('input')).filter((i) => i.checked).map((i) => i.value) });
        toast('Successor saved');
        render();
      } catch (e) { showError(err, e); }
    } } },
      el('div', { class: 'pair' }, field('Successor', n1), field('How to reach them', r1)),
      el('details', { open: !!s2.name }, el('summary', { text: 'Add a second successor' }), el('div', { class: 'pair', style: { marginTop: '8px' } }, field('Second successor', n2), field('How to reach them', r2))),
      el('fieldset', { class: 'stack', style: { border: '0', padding: '0', margin: '0' } }, el('legend', { style: { fontWeight: '600', marginBottom: '6px' }, text: 'What should happen' }), radios, albumWrap),
      err, el('div', { class: 'row' }, el('button', { class: 'btn primary', type: 'submit' }, current ? 'Save changes' : 'Name the successor')));
    return el('section', { class: 'card', id: accountId === S.me.id ? 'successor' : null }, el('h2', { text: `Successor for ${whose} archive` }),
      el('p', { class: 'soft small', text: 'If you die or can no longer manage your affairs, this person asks for your archive. The host or co-host confirms, a 30 day wait runs with a notice on the account, and then it is released as you choose here.' }),
      current ? el('p', { class: 'note ok', text: `Named ${dayUtc(current.updated)}.` }) : null, form);
  }

  function childCard(c) {
    const a = c.account;
    const area = el('div', {});
    const outBtn = el('button', { class: 'btn', type: 'button', on: { click: () => startTakeout(a.id, area, outBtn) } }, `Make a take-out for ${a.name}`);
    if (T.job && T.job.account === a.id) followTakeout(area, outBtn);
    const lookedArea = el('div', {});
    const hand = el('input', { type: 'date', value: (c.terms.child && c.terms.child.handover_on) || '' });
    const space = el('input', { type: 'number', min: '0.001', step: 'any', value: gbValue(c.terms.allotment_bytes) });
    const view = el('input', { type: 'checkbox', checked: c.terms.host_may_view });
    const err = errorLine();
    const form = el('form', { class: 'inline-form stack', hidden: true, on: { submit: async (ev) => {
      ev.preventDefault();
      const changes = {};
      const bytes = Math.round(parseFloat(space.value) * 1e9);
      if (bytes !== c.terms.allotment_bytes) changes.allotment_bytes = bytes;
      if (view.checked !== c.terms.host_may_view) changes.host_may_view = view.checked;
      if (hand.value && hand.value !== ((c.terms.child || {}).handover_on || '')) changes.handover_on = hand.value;
      if (!Object.keys(changes).length) return showError(err, new Error('Nothing is different from the terms now.'));
      try {
        const res = await api('POST', '/pb/1/terms/proposals', { account: a.id, changes });
        toast(res.status === 'accepted' ? 'Changed' : 'Sent. It waits for the host to accept.');
        render();
      } catch (e) { showError(err, e); }
    } } }, el('div', { class: 'pair' }, field('Space, in GB', space), field('Hand-over date', hand)),
      el('label', { class: 'choice' }, view, el('span', { text: 'The host may look at the photos' })), err,
      el('div', { class: 'row' }, el('button', { class: 'btn primary', type: 'submit' }, 'Propose the change')));
    return el('section', { class: 'card' },
      el('h2', { text: `${a.name}, a child you are guardian of` }),
      el('div', { class: 'legend', style: { marginTop: '0' } }, el('span', {}, el('b', { text: size(c.used) }), ` of ${size(c.terms.allotment_bytes)}`),
        el('span', {}, 'Hand-over: ', el('b', { text: c.terms.child && c.terms.child.handover_on ? dateText(c.terms.child.handover_on) : 'not set' })),
        el('span', {}, 'Successor: ', el('b', { text: c.readiness.successor_named ? 'named' : 'not yet' }))),
      el('div', { style: { margin: '8px 0 12px', maxWidth: '320px' } }, meter(c.used, c.terms.allotment_bytes)),
      el('div', { class: 'row' },
        el('a', { class: 'btn primary', href: `#/look/${a.id}` }, `Look at ${a.name}'s photos`),
        outBtn,
        el('button', { class: 'btn quiet', type: 'button', on: { click: () => { form.hidden = !form.hidden; } } }, 'Propose a change'),
        el('button', { class: 'btn quiet', type: 'button', on: { click: async () => {
          const v = await api('GET', `/pb/1/view/looked?account=${a.id}`);
          lookedArea.replaceChildren(el('h3', { text: 'Who has looked' }), v.views.length
            ? el('ul', { class: 'record' }, v.views.map((x) => el('li', {}, el('span', { class: 'soft num', text: whenUtc(x.at) }), el('span', { text: `${x.viewer_name} ${x.scope === 'file' ? 'opened one photo at full size' : 'opened the photos to look'}.` }))))
            : el('p', { class: 'soft', text: 'Nobody has looked.' }));
        } } }, 'Who has looked')),
      form, area, lookedArea);
  }

  function startTakeout(accountId, area, btn) {
    busy(btn, true, 'Making the take-out');
    api('POST', '/pb/1/takeout', { account: accountId }).then((job) => {
      T.job = job;
      followTakeout(area, btn);
    }).catch((e) => { busy(btn, false); toast(e.message); });
  }
  function followTakeout(area, btn) {
    clearTimeout(T.timer);
    const tick = async () => {
      if (!T.job) return;
      try {
        const j = await api('GET', `/pb/1/takeout/${T.job.id}`);
        T.job = j;
        if (j.status === 'building') {
          area.replaceChildren(el('p', { class: 'soft', text: `Copying ${j.done} of ${j.total || '?'} files` }));
          T.timer = setTimeout(tick, 700);
        } else if (j.status === 'ready') {
          if (btn) busy(btn, false);
          area.replaceChildren(el('div', { class: 'note ok' }, el('p', { text: `Ready: ${j.filename}, ${size(j.bytes)}. It stays on the Box for 7 days.` }),
            el('a', { class: 'btn primary', href: `/pb/1/takeout/${j.id}/download`, download: j.filename }, 'Download the take-out')));
        } else {
          if (btn) busy(btn, false);
          area.replaceChildren(el('p', { class: 'err', text: j.error || 'The take-out could not be made.' }));
        }
      } catch (e) { area.replaceChildren(el('p', { class: 'err', text: e.message })); }
    };
    tick();
  }

  // ----- box health ------------------------------------------------------------------

  async function screenBox() {
    const [h, desc] = await Promise.all([api('GET', '/pb/1/health'), fetch('/.well-known/photobox.json').then((r) => r.json())]);
    const b = h.health;
    const st = b.storage;
    const fx = b.fixity;
    const rows = [
      ['Copies', el('span', {}, el('b', { text: `${b.copies} copy, not protected` }), el('br'), el('span', { class: 'soft small', text: `The goal is ${b.copies_goal} copies, on 2 kinds of storage, 1 of them in another place.` }))],
      ['Last check', fx.last ? el('span', {}, el('b', { text: fx.ok ? 'Every file matched' : `${fx.problem_count} problem(s) found` }), ` on ${whenUtc(fx.last)}`, el('br'), el('span', { class: 'soft small', text: `A check runs every ${fx.interval_days} days. Next: ${dayUtc(fx.next_due)}.` })) : el('b', { text: 'No check has run yet' })],
      ['Space', el('span', {}, `${size(st.used)} stored. ${size(st.promised)} promised of ${size(st.box_bytes)} given to the Box.`, el('br'), el('span', { class: 'soft small', text: `${size(st.disk_free)} free on the disk.` }))],
      ['Co-host', b.cohost.named ? el('b', { text: b.cohost.name }) : el('b', { text: 'None named. There is no successor for this Box.' })],
      ['Disk', b.disk.installed_on ? `Bought ${dateText(b.disk.installed_on)}. Plan to replace it by ${dateText(b.disk.replace_by)}.` : 'The date the disk was bought is not known.'],
      ['Home network', b.home ? el('span', {}, `Encrypted at ${b.home.url}. Set up a new phone at ${b.home.setup_url}, code `, el('b', { text: b.home.code }), '.') : "Only the host's computer can reach this Box now."],
    ];
    const r = h.readiness;
    return frame('box',
      el('div', { class: 'head' }, el('div', { class: 'grow' }, el('h1', { text: 'How this Box is doing' }), el('div', { class: 'meta', text: 'Everyone in the Box sees this page.' }))),
      b.notices.map((n, idx) => el('div', { class: 'note ' + (idx === 0 ? 'warn' : 'warn') , text: n })),
      el('section', { class: 'card' }, el('div', { class: 'scroll' }, el('table', {}, el('tbody', {}, rows.map(([k, v]) => el('tr', {}, el('th', { scope: 'row', text: k }), el('td', {}, v))))))),
      el('div', { class: 'cols' },
        el('section', { class: 'card' }, el('h2', { text: 'Your readiness' }),
          el('div', { class: 'check' + (r.successor_named ? ' done' : '') }, el('span', { class: 'mark', text: r.successor_named ? '✓' : '○' }), el('span', { text: r.successor_named ? 'Successor named' : 'No successor yet' })),
          el('div', { class: 'check' + (r.last_takeout ? ' done' : '') }, el('span', { class: 'mark', text: r.last_takeout ? '✓' : '○' }), el('span', { text: r.last_takeout ? `Last take-out ${dayUtc(r.last_takeout)}` : 'No take-out yet' })),
          el('div', { class: 'check done' }, el('span', { class: 'mark', text: '✓' }), el('span', { text: `Account: open. The host ${r.host_may_view ? 'may' : 'may not'} look.` })),
          el('div', { class: 'row', style: { marginTop: '8px' } }, el('a', { class: 'btn', href: '#/account' }, 'Go to your account'))),
        el('section', { class: 'card' }, el('h2', { text: 'What the host can see' }),
          desc.applications.map((a) => el('div', {}, el('h3', { text: a.name }), el('p', { class: 'small', text: a.host_pathway }))),
          el('p', { class: 'small soft', text: 'The host can open any file on the computer\'s disk with other tools, outside Photo Box. Sealed accounts, which close that gap, arrive in the next version.' }))),
      el('section', { class: 'card' }, el('h2', { text: 'About this Box' }),
        el('p', { class: 'small' }, 'Box id: ', el('code', { text: desc.box })),
        el('p', { class: 'small soft', text: `${desc.software}. Protocol ${desc.protocol}. Kind of host: ${b.box.host_kind}.` }),
        el('p', { class: 'small' }, 'Photo Box is free software under the GNU Affero General Public License, version 3 or later. ', el('a', { href: '/pb/1/source', text: 'Download the source code this Box runs' }), '.')));
  }

  // ----- host console ------------------------------------------------------------------

  async function screenHost() {
    const [acc, inv, fix, h, log] = await Promise.all([
      api('GET', '/pb/1/host/accounts'), api('GET', '/pb/1/host/invites'), api('GET', '/pb/1/host/fixity'),
      api('GET', '/pb/1/health'), api('GET', '/pb/1/host/log?limit=40'),
    ]);
    const others = acc.accounts.filter((a) => a.account.id !== S.me.id);
    const waiting = acc.accounts.filter((a) => a.proposal && a.proposal.you_answer);
    const cohost = acc.accounts.find((a) => a.cohost);
    const last = fix.last;
    const scrollTo = (id) => () => document.getElementById(id).scrollIntoView({ behavior: 'smooth' });
    let next;
    if (waiting.length) next = [`${waiting.length === 1 ? '1 change waits' : waiting.length + ' changes wait'} for your answer.`, 'See the changes', scrollTo('people')];
    else if (!others.length) next = ['Invite the first person. They get their own space and their own sign-in.', 'Invite someone', scrollTo('invite')];
    else if (!cohost) next = ['Name a co-host: someone who can carry on, or close the Box properly, if you cannot.', 'Name a co-host', scrollTo('cohost')];
    else if (!last) next = ['Run the first check. It reads every file and compares it with its fingerprint.', 'Run a check', () => runCheck()];
    else if (!last.ok) next = [`The last check found ${last.problem_count} problem(s). Look at them now.`, 'See the problems', scrollTo('checks')];
    else next = [`Everything is in order. The next check runs ${dayUtc(h.health.fixity.next_due)}.`, null, null];

    async function runCheck(btn) {
      if (btn) busy(btn, true, 'Checking every file');
      try {
        const r = await api('POST', '/pb/1/host/fixity?wait=1', {});
        toast(r.result && r.result.ok ? 'Every file matched' : 'The check found problems');
      } catch (e) { toast(e.message); }
      render();
    }

    // storage
    const st = h.health.storage;
    const storageInput = el('input', { type: 'number', step: 'any', min: '0.05', value: gbValue(st.box_bytes) });
    const diskInput = el('input', { type: 'date', value: h.health.disk.installed_on || '' });
    const daysInput = el('input', { type: 'number', min: '1', max: '90', value: String(h.health.fixity.interval_days) });
    const setErr = errorLine();
    const settings = el('form', { class: 'inline-form stack', hidden: true, on: { submit: async (ev) => {
      ev.preventDefault();
      try {
        await api('POST', '/pb/1/host/settings', { storage_bytes: Math.round(parseFloat(storageInput.value) * 1e9), disk_installed_on: diskInput.value || null, fixity_days: parseInt(daysInput.value, 10) });
        toast('Saved');
        render();
      } catch (e) { showError(setErr, e); }
    } } }, el('div', { class: 'pair' }, field('Storage given to the Box, in GB', storageInput), field('Run a check every (days)', daysInput)), field('Date the disk was bought', diskInput), setErr,
      el('div', { class: 'row' }, el('button', { class: 'btn primary', type: 'submit' }, 'Save')));
    const storage = el('section', { class: 'card' }, el('h2', { text: 'Storage' }),
      el('div', { class: 'meter stack', role: 'img', 'aria-label': `${size(st.used)} stored, ${size(st.promised)} promised, of ${size(st.box_bytes)}` },
        el('i', { style: { width: ((st.used / st.box_bytes) * 100).toFixed(2) + '%' } }),
        el('i', { class: 'b', style: { width: (Math.max(0, st.promised - st.used) / st.box_bytes * 100).toFixed(2) + '%' } })),
      el('div', { class: 'legend' }, el('span', {}, el('b', { text: size(st.used) }), ' stored'), el('span', {}, el('b', { text: size(st.promised) }), ' promised'),
        el('span', {}, el('b', { text: size(st.promise_limit) }), ' most it may promise (85 per cent)'), el('span', {}, el('b', { text: size(st.box_bytes) }), ' given to the Box'), el('span', {}, el('b', { text: size(st.disk_free) }), ' free on the disk')),
      el('div', { class: 'row', style: { marginTop: '10px' } }, el('button', { class: 'btn quiet', type: 'button', on: { click: () => { settings.hidden = !settings.hidden; } } }, 'Change settings')), settings);

    // people
    const people = el('section', { class: 'card', id: 'people' }, el('h2', { text: `People (${acc.accounts.length})` }),
      el('p', { class: 'soft small', text: 'You see sizes and counts. You see photos only where the terms let you look, and every look is recorded for the holder.' }),
      acc.accounts.map((a) => personRow(a)));

    // invite
    const inviteCard = inviteForm(acc);

    const invList = inv.invites.filter((i) => i.status === 'waiting');
    const invites = invList.length ? el('section', { class: 'card' }, el('h2', { text: 'Invitations waiting' }),
      invList.map((i) => el('div', { class: 'person' }, el('div', { class: 'line1' }, el('b', { text: i.name }), el('span', { class: 'badge grey', text: i.kind === 'child' ? 'Child' : 'Adult' })),
        el('div', { class: 'facts' }, el('span', { text: `${size(i.allotment_bytes)}` }), el('span', { text: `Expires ${dayUtc(i.expires)}` })),
        el('div', { class: 'row' }, el('button', { class: 'btn small quiet danger', type: 'button', on: { click: async () => { await api('DELETE', `/pb/1/host/invites/${i.id}`); toast('Invitation cancelled'); render(); } } }, 'Cancel the invitation'))))) : null;

    // co-host
    const adults = others.filter((a) => a.account.kind === 'adult');
    const coSel = el('select', {}, el('option', { value: '', text: 'Nobody yet' }), adults.map((a) => el('option', { value: a.account.id, text: a.account.name, selected: a.cohost })));
    const coCard = el('section', { class: 'card', id: 'cohost' }, el('h2', { text: 'Co-host' }),
      el('p', { class: 'small', text: 'The co-host is the successor for this Box. If you die or cannot carry on, the co-host takes over, or closes the Box with 90 days of notice so everyone can take their photos with them.' }),
      adults.length ? el('div', { class: 'row' }, coSel, el('button', { class: 'btn primary', type: 'button', on: { click: async () => {
        await api('POST', '/pb/1/host/cohost', { account: coSel.value || null });
        toast(coSel.value ? 'Co-host named' : 'Co-host removed');
        render();
      } } }, 'Save')) : el('p', { class: 'soft', text: 'Invite an adult first. A co-host must have an account in this Box.' }));

    // checks
    const checkBtn = el('button', { class: 'btn primary', type: 'button', on: { click: () => runCheck(checkBtn) } }, 'Run a check now');
    const checks = el('section', { class: 'card', id: 'checks' }, el('h2', { text: 'Checks' }),
      el('p', { class: 'small soft', text: 'A check reads every stored file and compares it with the fingerprint taken when it arrived. It also checks the signed record.' }),
      last ? el('div', { class: 'note ' + (last.ok ? 'ok' : 'bad') }, el('b', { text: last.ok ? `Every file matched: ${last.files} files, ${size(last.bytes)}.` : `${last.problem_count} problem(s) found.` }), ` Checked ${whenUtc(last.at)}`) : el('p', { text: 'No check has run yet.' }),
      last && !last.ok ? el('div', { class: 'scroll' }, el('table', {}, el('thead', {}, el('tr', {}, el('th', { text: 'Problem' }), el('th', { text: 'Whose' }), el('th', { text: 'File' }))),
        el('tbody', {}, last.problems.slice(0, 50).map((p) => el('tr', {}, el('td', { text: plainProblem(p.kind) }), el('td', { text: p.name || '' }), el('td', {}, el('code', { text: p.path || '' }), p.detail ? el('div', { class: 'small soft', text: p.detail }) : null)))))) : null,
      last && !last.ok ? el('p', { class: 'small', text: 'A changed or missing original cannot be repaired from this Box alone. Ask the holder for their latest take-out. Keepers, which hold copies on other computers, arrive in a later version.' }) : null,
      el('div', { class: 'row' }, checkBtn));

    // record
    const verifyArea = el('div', {});
    const record = el('section', { class: 'card' }, el('h2', { text: 'The signed record' }),
      el('p', { class: 'small soft', text: 'Every decision in this Box, signed and linked to the one before it, so a changed or missing line shows.' }),
      el('div', { class: 'row' }, el('button', { class: 'btn', type: 'button', on: { click: async () => {
        const v = await api('GET', '/pb/1/host/log/verify');
        verifyArea.replaceChildren(el('div', { class: 'note ' + (v.ok ? 'ok' : 'bad'), text: v.ok ? `All ${v.count} records are intact.` : `${v.problems.length} problem(s): ${v.problems.map((p) => `line ${p.line}: ${p.problem}`).join(' ')}` }));
      } } }, 'Check the record')), verifyArea,
      el('details', {}, el('summary', { text: 'The latest 40 records' }), recordList(log.statements)));

    const home = h.health.home;
    const homeCard = el('section', { class: 'card', id: 'phones' }, el('h2', { text: 'Phones and other computers' }),
      home
        ? el('div', { class: 'stack' },
          el('p', {}, 'The Box answers on the home network at ', el('b', { text: home.url }), ', encrypted.'),
          el('p', {}, 'Each phone or computer is set up once at ', el('b', { text: home.setup_url }), ". It downloads the Box's certificate there and compares this code:"),
          el('p', { class: 'code-mid', text: home.code }),
          el('p', { class: 'soft small', text: `The certificate is renewed on its own. This one lasts until ${dateText(home.certificate_expires)}.` }))
        : el('div', { class: 'stack' },
          el('p', { text: 'Only this computer can reach the Box now. To let phones in on your home network, stop the Box (Ctrl+C in its window) and start it again with --home:' }),
          el('pre', { class: 'linkbox', text: 'python photobox.py serve --home --root <your Box folder>' }),
          el('p', { class: 'soft small', text: 'The Box then answers on the home network over HTTPS with its own certificate, and shows a page where each phone sets itself up once. Windows may ask whether Python may use private networks: allow private networks only.' })));

    return frame('host',
      el('div', { class: 'head' }, el('div', { class: 'grow' }, el('h1', { text: 'Host' }), el('div', { class: 'meta', text: `${S.box.name} · ${acc.accounts.length} ${acc.accounts.length === 1 ? 'account' : 'accounts'}` }))),
      el('section', { class: 'card next' }, el('h2', { text: 'Next step' }), el('p', { text: next[0] }), next[1] ? el('div', { class: 'row' }, el('button', { class: 'btn primary', type: 'button', on: { click: next[2] } }, next[1])) : null),
      people, el('div', { class: 'cols' }, inviteCard, el('div', {}, invites, coCard)), el('div', { class: 'cols' }, homeCard, storage), checks, record);
  }

  function plainProblem(kind) {
    return { changed: 'Changed since it arrived', missing: 'Missing', extra: 'Not on the list', log: 'Record', 'list changed': 'A list file changed', 'list missing': 'A list file is missing', 'signature bad': 'Signature does not match', 'signature missing': 'Signature missing' }[kind] || kind;
  }

  function personRow(a) {
    const p = a.account;
    const me = p.id === S.me.id;
    const badges = [];
    if (p.role === 'host') badges.push(el('span', { class: 'badge', text: 'Host' }));
    if (p.kind === 'child') badges.push(el('span', { class: 'badge grey', text: 'Child' }));
    if (a.cohost) badges.push(el('span', { class: 'badge', text: 'Co-host' }));
    badges.push(el('span', { class: 'badge grey', text: a.mode === 'open' ? 'Open' : 'Sealed' }));
    const area = el('div', {});
    const space = el('input', { type: 'number', step: 'any', min: '0.001', value: gbValue(a.allotment) });
    const view = el('input', { type: 'checkbox', checked: a.host_may_view });
    const err = errorLine();
    const form = el('form', { class: 'inline-form stack', hidden: true, on: { submit: async (ev) => {
      ev.preventDefault();
      const changes = {};
      const bytes = Math.round(parseFloat(space.value) * 1e9);
      if (bytes !== a.allotment) changes.allotment_bytes = bytes;
      if (!me && view.checked !== a.host_may_view) changes.host_may_view = view.checked;
      if (!Object.keys(changes).length) return showError(err, new Error('Nothing is different from the terms now.'));
      try {
        const res = await api('POST', '/pb/1/terms/proposals', { account: p.id, changes });
        toast(res.status === 'accepted' ? 'Changed' : `Sent. It waits for ${p.kind === 'child' ? a.guardian_name : p.name} to accept.`);
        render();
      } catch (e) { showError(err, e); }
    } } }, field('Space, in GB', space, `In use now: ${size(a.used)}. Space cannot go below that.`),
      me ? null : el('label', { class: 'choice' }, view, el('span', {}, 'The host may look at the photos', el('small', { text: 'Every look is recorded for the holder.' }))),
      err, el('div', { class: 'row' }, el('button', { class: 'btn primary', type: 'submit' }, me ? 'Change' : 'Propose the change')));
    const actions = [];
    if (a.proposal) {
      const pr = a.proposal;
      if (pr.you_answer) {
        actions.push(el('div', { class: 'note warn', style: { width: '100%' } }, `${pr.by_name} asks: ${describeChanges(pr.changes)}.`, el('div', { class: 'row', style: { marginTop: '8px' } },
          el('button', { class: 'btn primary small', type: 'button', on: { click: () => answer(pr.id, 'accept') } }, 'Accept'),
          el('button', { class: 'btn small', type: 'button', on: { click: () => answer(pr.id, 'decline') } }, 'Decline'))));
      } else {
        actions.push(el('span', { class: 'soft small', text: `Waiting for ${p.kind === 'child' ? a.guardian_name : p.name} to answer: ${describeChanges(pr.changes)}.` }));
        if (pr.you_proposed) actions.push(el('button', { class: 'btn small quiet', type: 'button', on: { click: () => answer(pr.id, 'withdraw') } }, 'Withdraw'));
      }
    } else {
      actions.push(el('button', { class: 'btn small', type: 'button', on: { click: () => { form.hidden = !form.hidden; } } }, me ? 'Change your space' : 'Propose a change'));
    }
    if (a.can_view) actions.push(el('a', { class: 'btn small', href: `#/look/${p.id}` }, 'Look at the photos'));
    return el('div', { class: 'person' },
      el('div', { class: 'line1' }, el('b', { text: p.name + (me ? ' (you)' : '') }), badges),
      el('div', { style: { maxWidth: '360px' } }, meter(a.used, a.allotment)),
      el('div', { class: 'facts' },
        el('span', { text: `${size(a.used)} of ${size(a.allotment)}` }), el('span', { text: `${a.files} files` }),
        me ? null : el('span', { text: a.host_may_view ? 'You may look' : 'You may not look' }),
        el('span', { text: a.readiness.successor_named ? 'Successor named' : 'No successor yet' }),
        el('span', { text: a.readiness.last_takeout ? `Take-out ${dayUtc(a.readiness.last_takeout)}` : 'No take-out yet' }),
        p.kind === 'child' ? el('span', { text: `Guardian: ${a.guardian_name}${a.handover_on ? ', hand-over ' + dateText(a.handover_on) : ''}` }) : null,
        el('span', { text: a.last_active ? `Last here ${dayUtc(a.last_active)}` : 'Not signed in yet' })),
      el('div', { class: 'row' }, actions), form, area);
  }

  function inviteForm(acc) {
    const name = el('input', { type: 'text', maxlength: 60 });
    const adult = el('input', { type: 'radio', name: 'ikind', value: 'adult', checked: true });
    const child = el('input', { type: 'radio', name: 'ikind', value: 'child' });
    const guardians = acc.accounts.filter((a) => a.account.kind === 'adult');
    const guardian = el('select', {}, guardians.map((a) => el('option', { value: a.account.id, text: a.account.name })));
    const hand = el('input', { type: 'date' });
    const freeGb = Math.max(0, (acc.promise_limit - acc.promised) / 1e9);
    const space = el('input', { type: 'number', step: 'any', min: '0.001', value: String(Math.max(0.001, Math.min(50, Math.floor(freeGb * 100) / 100))) });
    const view = el('input', { type: 'checkbox', checked: false });
    const childBits = el('div', { class: 'pair', hidden: true }, field('Guardian', guardian, 'The guardian accepts the terms for the child.'), field('Hand-over date', hand, 'When the account becomes the child\'s own.'));
    const sync = () => {
      childBits.hidden = !child.checked;
      view.checked = child.checked;
    };
    adult.addEventListener('change', sync);
    child.addEventListener('change', sync);
    const err = errorLine();
    const out = el('div', {});
    const btn = el('button', { class: 'btn primary', type: 'submit' }, 'Make the invitation link');
    const form = el('form', { class: 'stack', on: { submit: async (ev) => {
      ev.preventDefault();
      err.hidden = true;
      try {
        const r = await api('POST', '/pb/1/host/invites', {
          name: name.value, kind: child.checked ? 'child' : 'adult', allotment_bytes: Math.round(parseFloat(space.value) * 1e9),
          host_may_view: view.checked, guardian: child.checked ? guardian.value : null, handover_on: child.checked ? hand.value || null : null,
        });
        const link = (S.home ? S.home.url : location.origin) + r.link;
        const code = el('span', { style: { flex: '1' }, text: link });
        out.replaceChildren(el('div', { class: 'note ok' },
          el('p', {}, el('b', { text: `Invitation made for ${name.value}.` }), ` Send this link yourself, by text or email. It works once and lasts until ${dayUtc(r.expires)}.`),
          el('div', { class: 'linkbox' }, code, el('button', { class: 'btn small', type: 'button', on: { click: async () => {
            try { await navigator.clipboard.writeText(link); toast('Link copied'); } catch (_) {
              const range = document.createRange();
              range.selectNodeContents(code);
              const sel = window.getSelection();
              sel.removeAllRanges();
              sel.addRange(range);
              toast('Link selected. Copy it with Ctrl+C.');
            }
          } } }, 'Copy')),
          S.home
            ? el('p', { class: 'small', style: { marginTop: '8px' } }, 'If their phone has not been set up for this Box yet, send this first: ', el('b', { text: S.home.setup_url }), '. It takes them about 2 minutes, once.')
            : el('p', { class: 'small soft', style: { marginTop: '8px' }, text: 'This link only works on this computer, because the Box is not on the home network yet. See Phones and other computers.' })));
        name.value = '';
      } catch (e) { showError(err, e); }
    } } },
      field('Their name', name, 'They can change it when they join.'),
      el('div', { class: 'pair' }, el('label', { class: 'choice' }, adult, el('span', { text: 'An adult' })), el('label', { class: 'choice' }, child, el('span', { text: 'A child' }))),
      childBits,
      field('Space, in GB', space, `The Box can promise ${freeGb.toFixed(2)} GB more.`),
      el('label', { class: 'choice' }, view, el('span', {}, 'I may look at their photos', el('small', { text: 'Only if they agree to these terms. Every look is recorded for them. On by default for a child, off for an adult.' }))),
      err, el('div', { class: 'row' }, btn), out);
    return el('section', { class: 'card', id: 'invite' }, el('h2', { text: 'Invite someone' }), form);
  }

  // ----- a logged look (host under the terms, or a child's guardian) ---------------------

  async function screenLook(account) {
    let v = S.views[account];
    if (!v || new Date(v.until) <= new Date()) {
      v = await api('POST', `/pb/1/view/${account}`, {});
      S.views[account] = v;
    }
    const tl = await api('GET', `/pb/1/photos/timeline?account=${account}&limit=1000`);
    const items = tl.items;
    const back = S.me.role === 'host' && v.role === 'host' ? '#/host' : '#/account';
    const open = (item) => openViewer(items, items.indexOf(item), { watched: true });
    return frame(back === '#/host' ? 'host' : 'account',
      el('p', { class: 'small' }, el('a', { href: back, text: '‹ Back' })),
      el('div', { class: 'note watch', role: 'status' }, `You are looking at ${v.name}'s photos. ${v.name} can see each time you look, and each photo you open at full size. At ${timeUtc(v.until)} this view closes on its own.`),
      el('div', { class: 'head' }, el('div', { class: 'grow' }, el('h1', { text: `${v.name}'s photos` }), el('div', { class: 'meta', text: `${items.length} items · viewing copies only` })),
        el('button', { class: 'btn', type: 'button', on: { click: async () => { await api('DELETE', `/pb/1/view/${account}`); delete S.views[account]; go(back); } } }, 'Close the view')),
      items.length ? grouped(items, open) : el('p', { class: 'soft', text: 'There is nothing here yet.' }));
  }

  render();
})();
