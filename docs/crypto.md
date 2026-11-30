# Cryptography in Photo Box

Written for an outside reviewer. It lists every method, key and parameter in version 0.2.0, what each protects, and what is planned. Nothing here is invented: every method is a published standard from the Python `cryptography` package (version 50) or the Python and Node standard libraries.

## In use now

| Purpose | Method | Parameters | Where |
| --- | --- | --- | --- |
| File fingerprints | SHA-256 | Whole file, streamed in 1 MiB blocks | `core/util.py hash_file`, `core/bag.py` |
| Tag manifest | SHA-256 | Over `bagit.txt`, `bag-info.txt`, the payload manifest and every file under `meta/` | `core/bag.py refresh_tags` |
| Box signatures | Ed25519 | One key per Box, made at set-up | `core/keys.py` |
| What is signed | Canonical JSON | Keys sorted, no spaces, UTF-8, no floats, ASCII keys | `core/util.py canonical` |
| Statement chain | SHA-256 | Each record holds `sha256:` of the previous line's bytes | `core/statements.py` |
| Passphrases | scrypt | N = 2^15, r = 8, p = 1, 32-byte output, 16-byte random salt per person, 64 MiB memory cap | `core/people.py` |
| Passphrase compare | Constant time | `hmac.compare_digest` | `core/people.py` |
| Unknown names at sign-in | A dummy scrypt | Same cost as a real check, so timing does not reveal which names exist | `core/people.py sign_in` |
| Session tokens | Random | 32 bytes from `secrets`, stored only as SHA-256 | `core/people.py` |
| CSRF tokens | Random | 24 bytes from `secrets`, one per session | `core/people.py` |
| Invitation secrets | Random | 24 bytes from `secrets`, stored only as SHA-256, 7 days, used once | `core/people.py` |
| Ids | Random | 80 bits from `secrets`, base32 | `core/util.py new_id` |

### The Box key

- `keys/box-ed25519.pem`, PKCS 8, **not encrypted**. It is protected only by the operating system account that runs the Box.
- The Box id is the first 20 bytes of SHA-256 of the raw public key, in base32. It is not a secret.
- The public key is in `box.json`, the descriptor, every take-out (`box-public-key.txt`) and every archive signature file.
- Losing the key does not lose any photo: originals and lists stay readable. It means new signatures cannot match old ones. A key change (rotation) is not built; it would be a signed `key-change` statement made with the old key. Listed in `DECISIONS.md`.
- Someone who copies the key file can sign false statements and false archive signatures for that Box. The threat model covers this.

### Canonical JSON

Matches map.ca's Downloadable manifests (ADR 0073, `src/lib/downloadables/manifest.ts`). Python writes it with `json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)`. JavaScript writes it with a 6-line function that sorts keys (`tools/verify.mjs`). A test feeds the same value through both and compares the bytes (`test_core.py test_same_bytes_as_javascript`). Keys are plain ASCII so that Python's code point order and JavaScript's UTF-16 order agree. Numbers in signed records are whole numbers only.

### What a take-out proves

`verify.py` and `verify.mjs` check that every original matches its fingerprint, that no file was added or removed, that the lists match the tag manifest, that the Box signed that tag manifest with the key in `box-public-key.txt`, and that every statement in `statements.jsonl` carries a valid signature. They do not prove the key is the right Box's key: the holder should keep the Box id somewhere else as well, for example on their recovery sheet once that exists.

The Python script checks signatures only when the `cryptography` package happens to be installed, because the Python standard library has no Ed25519. It says so plainly. Node checks signatures with nothing installed.

### HTTPS at home (option A)

| Part | Method | Parameters |
| --- | --- | --- |
| Home signer | X.509 certificate authority, EC P-256 key, ECDSA with SHA-256 | 10 years; BasicConstraints CA with path length 0 (critical); KeyUsage certificate and CRL signing (critical); NameConstraints (critical) permitting only 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 100.64.0.0/10, 169.254.0.0/16, 127.0.0.0/8, fc00::/7, fe80::/10, ::1/128 and the DNS name `localhost` |
| Box certificate | EC P-256 key, ECDSA with SHA-256 | 397 days; renewed at start when 30 days are left or the home address changes; SAN of the home address, 127.0.0.1 and `localhost`; ExtendedKeyUsage server authentication; KeyUsage digital signature |
| Connection | Python's `ssl` module | TLS 1.2 minimum, the module's default cipher choices; each handshake in its own thread with a 30 second limit |
| The code a person compares | SHA-256 of the signer certificate (DER), first 16 hex characters in 4 groups | The full 64 characters are shown on the setup page |

Both keys are stored unencrypted in `keys/` (`home-signer.key`, `home-server.key`), like the Box key, so the Box can restart and renew without a person. The name constraints limit what a stolen signer key can do; a test proves a certificate for `bank.example.com` or a public address made with that key is rejected by a standard verifier (`cryptography.x509.verification`). Whether every phone's browser enforces name constraints on a certificate authority a person installed has not been checked device by device; recent Chrome, Android and Apple systems are documented to.

## Not encrypted in version 0.2.0

- Originals, viewing copies, captions and albums are stored as plain files. A host, or anyone with the disk, can open them outside Photo Box. The screens say so.
- On the Box's own computer the Box answers plain HTTP at `localhost`; that never leaves the machine. On the home network it answers only HTTPS (above). The phone setup page and the certificate download are plain by necessity, which is why a person compares the code.
- The statement log and the index are plain. The log holds no names of people or photos by design.

## Planned for sealed accounts (phase 2)

To be reviewed by someone outside the project before any of it ships.

| Purpose | Planned method | Notes |
| --- | --- | --- |
| Account key | 32 random bytes made on the holder's device | Never sent to the Box in the clear |
| File encryption | AES-256-GCM in 1 MiB pieces | Per-file random 32-byte file key; piece nonce = 8 random bytes per file + 4-byte piece counter; the last piece carries a final flag in its associated data so a cut-off file fails |
| Key wrapping | AES-256-GCM (or AES key wrap, RFC 3394) under the account key | One wrapped file key per file, stored beside the sealed file |
| Sealed manifest | The plain-file fingerprints and names, sealed under the account key | Lets a sealed take-out be checked after unsealing |
| Passphrase to key | scrypt or Argon2id with a published parameter set | Unwraps the account key for daily use |
| Recovery | Shamir secret sharing over GF(256), 2 of 3 | Shares: printed sheet (with the Box id and a checksum), successor, host. Use a published, reviewed implementation; do not write one |
| Browser side | Web Crypto (`crypto.subtle`) for AES-GCM and key import | Only available on a secure address. This is why HTTPS at home must be settled first |

Open questions for the reviewer, also in `DECISIONS.md`:

1. Whether the host's share should be held by the Box software (convenient) or printed by the host (safer if the Box is stolen).
2. Whether the successor's share is given at once or only when the holder chooses.
3. Whether a sealed archive should still have a Box signature over the sealed bytes (it should, so the check works) and what the holder can check without the key.
4. scrypt or Argon2id for the passphrase. The installed `cryptography` 50 offers Argon2id on this PC (checked 2026-11-30), so neither needs a new dependency here. Whether it does on every platform Photo Box will ship to (it depends on the OpenSSL underneath) must be checked before choosing.

## Planned for keepers (phase 4)

- Container files are sealed with AES-256-GCM under a key the keeper never sees.
- Challenges: the Box sends a random range, a container id and a fresh 32-byte value; the keeper answers SHA-256(value || bytes in range). The Box keeps enough fingerprints of ranges, made before the copy left, to check answers without holding a second copy.
- Each keeper has its own Ed25519 key. A pledge is signed by both the Box and the keeper.
