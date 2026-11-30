# Photo Box protocol, version 1

Status: parts 1 to 6 are built and tested in Photo Box 0.2.0. Parts 7 to 9 are specified here so the shapes are right from the start; they are not built.

This document is for anyone building or checking a Photo Box, including a different program that wants to work with one. It describes what is stored, what is signed, and the calls a Box answers.

## Words

- **Box**: one install of Photo Box on one machine, with its storage.
- **Host**: the person, company or community that owns and runs a Box.
- **Account holder** (holder): a person the host has given space to.
- **Archive**: everything one holder keeps in a Box.
- **Original**: a file exactly as it was uploaded. Never changed.
- **Fingerprint**: the SHA-256 hash of a file's bytes, written in lower-case hexadecimal. Two files with the same fingerprint are the same file.
- **Statement**: a small signed record of a decision.
- **Canonical JSON**: the one exact way of writing a JSON value so that a signature over it can be checked anywhere (defined in part 5).

## Part 1. Identity

A Box makes an Ed25519 key pair when it is set up (`keys/box-ed25519.pem`, PKCS 8).

The **Box id** is `box-` followed by the first 20 bytes of SHA-256 of the raw 32-byte public key, in lower-case base32 with no padding. Example: `box-zescga766cbrvqzus5b6m3xowwuipgcn`.

An account has a random id issued by its Box: `acct-` followed by 16 base32 characters (80 random bits). Other ids follow the same form with their own prefix: `inv-` invitation, `prop-` proposal, `alb-` album, `up-` upload, `out-` take-out, `view-` logged view.

Account key pairs are reserved for phase 2 (sealed accounts and printed recovery sheets). Version 1 does not use them.

## Part 2. Objects

A stored file is named by its fingerprint. In calls it is the 64 hex characters; in statements and lists it is `sha256:<hex>` where a type marker is useful.

When an upload finishes, the Box:

1. computes the fingerprint as the pieces arrive;
2. moves the complete file into the archive with an atomic rename;
3. reads the file back from disk and fingerprints it again;
4. only then reports `"verified": true`.

If the read-back does not match, the file is moved to `quarantine/` and the upload fails with a plain message. It is never added.

Inside one archive, the same file is stored once. The second upload returns `"duplicate": true` and the existing record. Files are not shared between archives: two holders with the same photo each keep their own copy. This keeps archives separable and is required for sealed accounts later.

## Part 3. Archive

Each archive is a BagIt bag (RFC 8493), the folder format used by libraries and archives:

```
archives/acct-.../
  bagit.txt                  BagIt-Version: 1.0
  bag-info.txt               who, when, size (Payload-Oxum)
  manifest-sha256.txt        <fingerprint>  data/<year>/<year-month>/<name>
  tagmanifest-sha256.txt     fingerprints of bagit.txt, bag-info.txt, the manifest and every file under meta/
  photobox-signature.json    the Box's signature over tagmanifest-sha256.txt
  data/<year>/<year-month>/<original name>
  meta/box/files.jsonl       one line per file: fingerprint, path, original name, size, date added
  meta/box/successor.json    the holder's successor and wish (when named)
  meta/<application>/...     each application's own notes
```

Rules:

- Files go under `data/<year>/<year-month>/` using the date taken when an application can read it, the date the device gave the file next, then the upload date.
- File names are cleaned: path parts, control characters, `< > : " / \ | ? *`, leading and trailing dots and spaces, and Windows device names (`CON`, `NUL`, `COM1` and so on) are removed or changed. If a name is taken, the Box adds `-` and the first 8 characters of the fingerprint.
- Paths in the manifests use `/` and percent-encode only `%`, carriage return and line feed, as RFC 8493 requires.
- `photobox-signature.json` is a tag file left out of the tag manifest on purpose, because it signs the tag manifest.
- Viewing copies are not in the bag. They live in `cache/acct-.../`, do not count against the allotment, and can always be made again.

The signature file:

```json
{"v":1,"box":"box-...","public_key":"<base64>","file":"tagmanifest-sha256.txt",
 "sha256":"<fingerprint of the tag manifest>","signed_at":"2026-11-30T15:00:00Z",
 "signature":"<base64 Ed25519 over canonical JSON of this object without signature>"}
```

An archive can be read with no Photo Box software: the originals are ordinary files and the lists are plain text.

## Part 4. Account terms

The terms are the written agreement between the host and one holder. They are carried in `terms` statements (part 5).

```json
{"v":1,"mode":"open","host_may_view":false,"allotment_bytes":107374182400,
 "notice_days":{"leaving":30,"closing":90,"release_wait":30},
 "map_delivery_allowed":false,
 "child":null}
```

For a child's account, `child` is `{"guardian":"acct-...","handover_on":"2038-09-01"}`.

**Sides.** The host speaks for the host side. The holder speaks for the holder side, except on a child's account, where the guardian does. One person can hold both sides (the host's own account, or a host who is also a child's guardian); then a proposal takes effect at once and the statement records `"accepted_side":"both"`.

**Changes.** One side proposes (`terms-proposal`). The other side accepts (`terms`) or declines (`terms-declined`). The side that proposed can withdraw (`terms-withdrawn`). One change waits at a time per account. Nobody accepts their own proposal.

**What can change in version 1:** `allotment_bytes`, `host_may_view`, and `child.handover_on`. A proposal to make an account `sealed` is refused with "Sealed accounts arrive in the next version". `map_delivery_allowed` is refused until part 9.

**Limits enforced in every kind of account:**

- An allotment cannot be set below what the account uses, including uploads still arriving.
- The total promised (every account's allotment plus every open invitation) cannot pass 85 per cent of the storage the host gave the Box.
- Take-out is never blocked.
- The host cannot delete an original. In version 1 the software deletes no original at all.

Default terms: `host_may_view` is true for a child's account and false for an adult's.

## Part 5. Statements

### Canonical JSON

A value is written with object keys sorted, arrays in their order, no spaces, UTF-8, and no floating-point numbers. This is the same rule as map.ca's Downloadable manifests (ADR 0073). Every key in a signed record is plain ASCII, so the sort order is the same in every language. A JavaScript version is 6 lines (see `tools/verify.mjs`).

### A record

Each statement is one line of canonical JSON in `log/statements.jsonl`:

```json
{"account":"acct-...","at":"2026-11-30T15:00:00Z","body":{...},"box":"box-...",
 "prev":"sha256:<hash of the previous line>","seq":7,"sig":"<base64>","type":"terms","v":1}
```

- `sig` is Ed25519 over the canonical JSON of the record without `sig`.
- `prev` is `sha256:` and the SHA-256 of the previous line's bytes (without its line break). The first record's `prev` is `sha256:` and 64 zeros.
- `seq` counts from 1 with no gaps.
- `account` is present when the statement is about one account.

A changed line breaks its signature and the next line's link. A removed line breaks the count and a link. The check (`photobox.py check`, or Run a check) walks the whole log.

**Bodies never hold the names of people, photos, captions or album titles.** Names live in `people/`, and the holder's own notes live in their archive. The log can be shown to the host and handed out in take-outs without spreading them.

If a power cut leaves half a line at the end, the Box moves it to `log/statements.torn-<time>.txt` and carries on. It never deletes it.

### Types in version 1

| Type | About an account | Body |
| --- | --- | --- |
| `box-created` | no | `name`, `host_kind`, `storage_bytes`, `public_key` |
| `box-settings` | no | any of `storage_bytes`, `disk_installed_on`, `fixity_days` |
| `account-opened` | yes | `kind` (adult or child), `role` (host or holder), `guardian` |
| `invitation` | no | `invite`, `kind`, `allotment_bytes`, `host_may_view`, `expires` |
| `invitation-cancelled` | no | `invite` |
| `terms` | yes | `terms`, `proposed_by`, `proposed_side`, `accepted_by`, `accepted_side`, and `invite` or `proposal` |
| `terms-proposal` | yes | `proposal`, `changes`, `by`, `side` |
| `terms-declined` | yes | `proposal`, `by` |
| `terms-withdrawn` | yes | `proposal`, `by` |
| `co-host` | no | `account` (or null when removed) |
| `successor` | yes | `named` (1 or 2), `wish` (all, albums, delete), `record_sha256` |
| `album-share` | yes | `album`, `with` (account ids; empty when sharing stops) |
| `host-view` | yes | `viewer`, `role` (host or guardian), `scope` (archive or file), `grant`, and `until` or `file` |
| `takeout-receipt` | yes | `job`, `files`, `bytes`, `tagmanifest_sha256`, `zip_sha256` |

Reserved for later versions: `seal`, `recovery-share`, `release-request`, `release`, `leaving`, `deletion-receipt`, `box-closing`, `keeper-pledge`, `keeper-challenge`, `map-release`, `map-withdraw`.

### Logged views

A host whose terms allow it, or a child's guardian, can open a view of an archive. Opening it writes a `host-view` statement with `scope: archive` and creates a grant that lasts 30 minutes. While it lasts, the viewer sees small viewing copies. Each photo or video opened at full size writes another `host-view` statement with `scope: file`. No route serves a holder's file to the host without one of these statements (a test checks this). A view ends at once when the terms stop allowing it, or when the viewer closes it. Originals are never served to a viewer.

## Part 6. Calls

### The descriptor

`GET /.well-known/photobox.json`, open to anyone who can reach the Box:

```json
{"protocol":1,"software":"Photo Box 0.2.0","box":"box-...","public_key":"<base64>","name":"The Martin family photos",
 "applications":[{"id":"photos","name":"Photos","version":"0.1.0","stores":"...","host_pathway":"...","sealed_meaning":"..."}],
 "supports":{"modes":["open"],"uploads":"pieces","takeout":"bagit","keepers":false,"map":false}}
```

### Rules for every call

- Calls live under `/pb/1/`. Answers are JSON. An error is `{"error":"<a plain sentence a person can act on>"}` with a fitting HTTP status (400, 401, 403, 404, 409, 413, 421, 429).
- Every call that changes something needs the header `X-PB-Request: 1`. Once signed in, it also needs `X-PB-CSRF` with the token from `GET /pb/1/session`.
- A request with an `Origin` header from another site is refused.
- The `Host` header must be an IP address or a name the host allowed (`localhost` by default). Anything else gets 421.
- The session is a cookie `pb_session`: HttpOnly, SameSite=Strict, 14 days.

### The home network side

A Box started with `--home` answers in 3 places (see `https-at-home.md`):

- `http://localhost:<port>`: the host's own computer. Plain.
- `https://<home address>:<port>`: everyone else on the home network. TLS 1.2 or newer, with a certificate from the Box's own home signer. Cookies carry `Secure`. `POST /pb/1/setup` is refused here (403).
- `http://<home address>:<setup port>`: the phone setup page. It answers only `GET /`, `GET /home-signer.crt` (DER, `application/x-x509-ca-cert`), `GET /home-signer.pem`, and the page's stylesheet and icon. Everything else is 404.

`GET /pb/1/session` tells a signed-in person `secure` (whether this connection is encrypted) and `home`: `{url, setup_url, code, fingerprint, certificate_expires}`, or null when the Box is on this computer only. The health call carries the same `home`.

### Source code

`GET /pb/1/source`, open to anyone who can reach the Box, downloads a zip of the exact program the Box runs (GNU AGPL section 13). It holds the program, the tests, the documents and the licence, never a Box's data or keys.

### Session group

| Call | What it does |
| --- | --- |
| `GET /pb/1/session` | Whether the Box is set up, its name, who is signed in, the CSRF token |
| `POST /pb/1/setup` | Set up a Box. Only from the machine itself, and only once |
| `POST /pb/1/session/signin` | `{name, passphrase}`. 5 wrong tries in 15 minutes from one address or for one name: wait |
| `POST /pb/1/session/signout` | End the session |
| `POST /pb/1/session/invite` | `{token}`: the invitation in plain words, with the proposed terms |
| `POST /pb/1/session/join` | `{token, name, passphrase, accept: true}`, plus `guardian_passphrase` for a child |
| `GET /pb/1/people` | Names and ids of the people in this Box, for sharing |

Invitation links carry their secret after `#`, so it never reaches a server log: `/#/join/<token>`. A link works once and lasts 7 days. The Box keeps only its SHA-256.

### Terms group

| Call | What it does |
| --- | --- |
| `GET /pb/1/terms` | My terms, use, readiness, changes waiting, and the children I am guardian of |
| `POST /pb/1/terms/proposals` | `{account?, changes}` |
| `POST /pb/1/terms/proposals/{id}/accept` (or `decline`, `withdraw`) | Answer a change |
| `GET /pb/1/terms/statements?account=` | Every statement about my account, or a child's I guard |

### Archive group

| Call | What it does |
| --- | --- |
| `GET /pb/1/archive/usage` | Used, allotment, left, file count |
| `GET /pb/1/archive/files?after=&limit=` | My files, newest first |
| `GET /pb/1/archive/files/{sha256}/original` | Download my original (owner only, as an attachment, never shown inline) |
| `POST /pb/1/archive/uploads` | `{name, size, modified?}` starts an upload. Refused with 413 if it would pass the allotment |
| `PUT /pb/1/archive/uploads/{id}?offset=N` | One piece, up to 8 MB. It must start where the last one ended (409 says where) |
| `GET /pb/1/archive/uploads/{id}` | How much has arrived, so an upload can resume |
| `POST /pb/1/archive/uploads/{id}/finish` | Place, read back, fingerprint, answer `{verified, duplicate, file}` |
| `DELETE /pb/1/archive/uploads/{id}` | Give up an upload |
| `GET` and `POST /pb/1/archive/successor` | Read or name the successor (holder, or a child's guardian) |
| `POST /pb/1/view/{account}` | Open a logged view (host under the terms, or a child's guardian) |
| `DELETE /pb/1/view/{account}` | Close it |
| `GET /pb/1/view/looked?account=` | Who has looked at my archive, or a child's I guard |

Uploads still arriving survive a restart of the Box. Abandoned uploads are removed after 7 days.

### Take-out group

| Call | What it does |
| --- | --- |
| `POST /pb/1/takeout` | `{account?}` starts a take-out (holder, the child themself, or a child's guardian) |
| `GET /pb/1/takeout/{id}` | Progress |
| `GET /pb/1/takeout/{id}/download` | The zip file |

A take-out zip holds `README.txt`, `verify.py`, `verify.mjs`, `box-public-key.txt`, `statements.jsonl` (every statement about the account) and `bag/` (the whole archive). Both scripts need nothing installed beyond Python 3 or Node. Their exit codes: 0 all good, 1 a file changed, is missing or extra, 2 a signature does not match, 3 not a take-out, 64 wrong use. Making a take-out writes a `takeout-receipt`. Finished take-outs stay on the Box for 7 days.

### Health group

`GET /pb/1/health` gives everyone: copies (1 in version 1), the last check and its result, the next check, storage given, promised, used and free, whether a co-host is named, the disk's age, and plain notices. It also gives the caller's own readiness: open or sealed, successor named, date of the last take-out.

### Host group (host only)

| Call | What it does |
| --- | --- |
| `GET /pb/1/host/accounts` | Each account's sizes, counts, terms, readiness and waiting change. Never a photo, a file name or a caption |
| `GET` and `POST /pb/1/host/invites`, `DELETE /pb/1/host/invites/{id}` | Invitations |
| `POST /pb/1/host/cohost` | `{account}` names the co-host (an adult other than the host) |
| `POST /pb/1/host/settings` | Storage given, date the disk was bought, days between checks |
| `GET` and `POST /pb/1/host/fixity` | The last check; run one (`?wait=1` waits for the result) |
| `GET /pb/1/host/log?before=&limit=` and `GET /pb/1/host/log/verify` | The statement log, and a check of it |

### Application calls

Each application adds calls under `/pb/1/<application id>/`. Photos adds:

| Call | What it does |
| --- | --- |
| `GET /pb/1/photos/timeline?account=&before=&limit=&hidden=1` | Items by date taken, newest first (owner, or a logged view) |
| `GET /pb/1/photos/item/{owner}/{sha256}` | One item (owner, a share, or a logged view) |
| `GET /pb/1/photos/copy/{owner}/{sha256}/{t,v,video}` | Viewing copies: 480 px, 2,048 px, or a video repackaged without its metadata |
| `POST /pb/1/photos/notes` | `{hash, title?, caption?, hidden?}` |
| `GET` and `POST /pb/1/photos/albums` | My albums and those shared with me; make one |
| `GET /pb/1/photos/albums/{owner}/{album}` | An album (owner, a person it is shared with, or a logged view) |
| `POST /pb/1/photos/albums/{album}` | `{title?, add?, remove?}` |
| `POST /pb/1/photos/albums/{album}/share` | `{with: [account ids]}` writes `album-share` |
| `DELETE /pb/1/photos/albums/{album}` | Removes the album, never the photos |

People an album is shared with see viewing copies only. They never get originals, file names or location data.

## Part 7. Sealed accounts (phase 2, not built)

- The holder's device encrypts each file and its viewing copies with AES-256-GCM before upload, in pieces of 1 MiB, each piece with its own nonce derived from a per-file random value and the piece number. The file key is wrapped by the account key.
- The Box stores and fingerprints the sealed bytes. The fingerprints of the plain files live inside a sealed manifest only the holder can read, so a sealed take-out can still be checked file by file after unsealing.
- The account key is split by Shamir's method into 3 shares, any 2 of which rebuild it: the holder's printed recovery sheet, the successor, and the host.
- "Turn on all security" on an open account: the holder's device supplies the key, the Box seals the archive in place, discards the key, turns the host view off, and writes a `seal` statement. That statement says plainly that older backup copies stay open until they are replaced; the Box replaces them and reports when the last open copy is gone.
- A child's account cannot be sealed until hand-over.
- Every method and parameter goes to an outside review before phase 5. See `docs/crypto.md`.

Requirement carried from now: a browser can only use its encryption functions on a secure address. See `docs/https-at-home.md`.

## Part 8. Keepers (phase 4, not built)

- A keeper is any computer whose owner opted in. It pledges a set number of GB (a `keeper-pledge` statement signed by both the Box and the keeper's own key).
- The pledge is held as fixed-size sealed container files with no names, no counts and no sign of how full they are. The keeper's owner can see that the files exist and can delete them. The Box says so.
- The Box challenges each keeper on a schedule: "send the SHA-256 of bytes A to B of container C, with this fresh number mixed in". A keeper that fails is replaced: the Box copies again to another keeper.
- Keepers connect outward to the Box. A keeper never opens a port.
- Whole sealed copies on 2 or 3 keepers come first. Splitting data into pieces across many keepers is a later option.
- A holder can recover their own archive from the keepers with their recovery shares, even if the first host is gone.

## Part 9. Delivery to the map (phase 6, not built)

- Follows map.ca ADR 0085: the map keeps a pointer and a fingerprint; the Box serves the work.
- Three things must all be true: the holder has a map.ca membership, the account terms carry `map_delivery_allowed: true` (which needs the host's agreement, because delivery uses the host's machine and connection), and the holder chose that photo.
- The Box serves a map-sized copy: 1,600 px on the long edge, at most 1.5 MB, with all metadata and location removed (the limits in map.ca's `imageDimensions.ts`). EXIF location is never used as a pin location (ADR 0052).
- A `map-release` statement records each release. A `map-withdraw` statement ends it, and the Box stops serving that copy.
- A sealed account releases a photo by making an open map-sized copy of that one photo on the holder's device.
- map.ca's side needs its own ADR: the image origin rule (`imageOrigin.ts` accepts only map.ca's bucket today), membership, and the moderation gate.

## Versioning

The protocol number is in every descriptor and in `box.json`. A Box answers only `/pb/1/` in this version. A later version adds `/pb/2/` and keeps `/pb/1/` working for at least one major release. Statements carry `"v":1`; a reader ignores fields it does not know and refuses a version it does not know.
