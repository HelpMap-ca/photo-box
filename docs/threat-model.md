# Threat model

Who could harm whom in a Photo Box, and what stops them. Written for version 0.2.0 (open accounts, one Box, home network only, encrypted on the home network), with the changes sealed accounts and keepers bring.

## What is worth protecting

1. **The photos themselves.** Loss is the worst outcome: a family archive cannot be made again.
2. **Privacy.** Who sees which photo, and where a photo was taken (location data in originals).
3. **The agreement.** The terms between a host and each holder, and the record of what happened.
4. **The way out.** A holder's ability to leave with everything, at any time, whatever happens to the host.

## The people and machines involved

| Who | Trusted with | Not trusted with |
| --- | --- | --- |
| Host | Running the machine, sizes and counts, keeping it healthy | Holders' photos, unless the terms allow a logged view |
| Co-host | Carrying on or closing the Box if the host cannot | Holders' photos |
| Holder | Their own archive | Anyone else's archive, except albums shared with them |
| Child | Their own photos | Their own terms (the guardian holds them) |
| Guardian | A child's terms, a logged view of the child's archive | The child's photos without a logged record |
| Successor | Receiving an archive after the release process | Anything before it |
| Someone on the home network | Nothing | Everything |
| A web page somewhere else, open in a holder's browser | Nothing | Everything |
| A thief with the disk | Nothing | Everything |
| A keeper's owner (phase 4) | Holding sealed bytes | Reading them, or knowing what they are |

## Threats and what stops them

### Losing the photos

| Threat | What stops it now | Gap |
| --- | --- | --- |
| A disk fails | Nothing in the Box. The health page says "1 copy, not protected" to everyone and asks each holder to keep a take-out at home | Keepers (phase 4) |
| A file rots or is changed quietly | The check reads every file against its fingerprint (weekly by default) and names the file and its owner | A damaged file cannot be repaired from the Box alone until keepers exist |
| A crash mid-upload | Pieces go to `staging/`, the file moves in with an atomic rename, the manifest line follows; on start the Box adds any complete file left off the list. Tested | None known |
| A crash mid-write of a list | Every list is written to a temporary file, flushed to disk, then renamed | None known |
| A half-written last line in the log | Moved aside to `statements.torn-*.txt`, never deleted | None known |
| The software deletes something | Version 0.1.0 deletes no original at all. Abandoned uploads and old take-out zips are the only things removed | Deleting with receipts (phase 3) must keep this rule: a person, a wait, a receipt |
| The index is lost or corrupt | It is rebuilt from the folders on start. Tested | Sessions end; people sign in again |
| The host dies | The co-host. The Box says "no successor for this Box" until one is named | The co-host takeover flow (phase 3); the printed recovery sheet (phase 2) |
| The software is gone in 30 years | Archives are BagIt folders of ordinary files with plain text lists. Take-outs carry their own check scripts | None for open accounts. Sealed take-outs will need their unseal script kept with them |

### Privacy

| Threat | What stops it now | Gap |
| --- | --- | --- |
| The host looks at a holder's photos in Photo Box | Only through a logged view, only when the terms allow it. Opening the view and each full-size open writes a signed statement the holder reads under Who has looked. No route serves a holder's file to the host without one (tested). Thumbnails need an open view (tested) | None inside Photo Box |
| The host opens the files on disk with other tools | **Nothing.** Open accounts are plain files. The terms, the Box page and the account page say so | Sealed accounts (phase 2) |
| Another holder reads a photo | Every read goes through one check: owner, a share the owner made, or a logged view. Tested with 2 accounts | None known |
| A shared album leaks where a photo was taken | Viewing copies carry no metadata (tested with a photo holding GPS). People an album is shared with never get originals, file names or the location flag | Video viewing copies rely on ffmpeg dropping container metadata (`-map_metadata -1`); not tested against every camera's format |
| The host console shows content | It carries sizes, counts, terms and readiness only (tested) | None known |
| The log leaks content | Statement bodies hold ids, never names of people, photos, captions or album titles | None known |
| The browser keeps copies after a view ends | Copies seen through a share or a view are sent with `Cache-Control: no-store` | A screenshot cannot be stopped by any software |
| A photo is shown on the map | Not possible in this version. Terms say "Nothing is shown on any map" | Phase 6 needs membership, host agreement and a per-photo choice |

### The agreement

| Threat | What stops it now | Gap |
| --- | --- | --- |
| The host changes terms alone | Every change is a proposal the other side must accept. Tested | None known |
| The host cuts an allotment to force someone out | An allotment cannot go below what is used | Leaving and closing flows (phase 3) |
| The host blocks a take-out | No setting does. A holder can always start one | A host can switch the machine off; keepers (phase 4) and the holder's own take-outs answer that |
| Someone edits or removes a record | Every record is signed and chained. A changed line, a removed line or a foreign key shows in the check. Tested | A host who holds the key can write a new, false log from the start. Take-outs carry signed copies of each holder's records, so a holder can show the earlier version |
| The Box over-promises space | Total promised cannot pass 85 per cent of what the host gave the Box, counting open invitations. Tested | The host can still fill the disk with other files. The health page warns when free space is below what was promised |

### Attacks from outside

| Threat | What stops it now | Gap |
| --- | --- | --- |
| Someone on the internet | The Box listens on `127.0.0.1` only, unless the host starts it with `--home`, and then only on a home network address (public addresses are refused). No port is opened to the internet | Phase 5 needs a security review before any outside access |
| Someone on the home network reads passphrases or photos in transit | On the home network the Box answers only over HTTPS (TLS 1.2 or newer) with a certificate from its own home signer. Plain HTTP is used only on the Box's own computer (`localhost`), where nothing leaves the machine. Tested | A device that skips the certificate install and clicks through the browser's warning is not protected; the setup page tells people not to |
| Someone on the home network swaps the certificate while a phone is being set up | The phone compares a 4-group code (from the certificate's SHA-256 fingerprint) with the host's screen | A person who skips the comparison is not protected |
| The home signer's key is stolen | Name constraints: it can only vouch for home network addresses and `localhost`, never a public website. Tested with `bank.example.com` and a public address | A thief could still pretend to be the Box on the same home network. The key is stored unencrypted in `keys/` so the Box can renew its certificate unattended |
| Guessing passphrases | scrypt, at least 10 characters, 5 tries per 15 minutes per address and per name | The limit resets when the Box restarts |
| A web page elsewhere makes the browser act (CSRF) | Every change needs a custom header and a per-session token; SameSite=Strict cookies; other origins refused. Tested | None known |
| A web page elsewhere reaches the Box by a look-alike name (DNS rebinding) | Only IP addresses and allowed names are answered (421 otherwise). Tested | None known |
| An uploaded file runs as a page | Originals are only ever sent as downloads with `nosniff` and a sandbox policy. Only viewing copies the Box made are shown. Strict content security policy, no inline scripts, nothing from outside | None known |
| A crafted file name escapes the archive | Names are cleaned and every path is checked to sit inside the account's `data/` folder. Tested with `..\..\people\evil.jpg` | None known |
| A crafted image attacks the image reader | Pillow's size limit; any failure only means no viewing copy | Pillow and ffmpeg are large programs with their own bugs; keep them updated |
| Setting up someone else's Box | Set-up works only from the machine itself and only once | None known |
| A stolen session cookie | HttpOnly, SameSite=Strict, 14 days; `Secure` on the home network side, so it never travels unencrypted there | None known |

### The disk or the key falls into the wrong hands

| Threat | What stops it now | Gap |
| --- | --- | --- |
| Theft of the machine or disk | Nothing for open accounts | Sealed accounts; full-disk encryption of the machine (recommended in `hardware-spec.md`) |
| Copying the Box key | Nothing beyond the operating system's file permissions | Someone with the key can sign false records. Key rotation and an encrypted key file are open decisions |
| Copying `people/` | Passphrases are stored only as scrypt hashes with a salt each | Weak passphrases can still be guessed offline |

## Keepers (phase 4), in advance

A keeper's owner can delete the sealed file but cannot read it or tell what it holds. The Box therefore assumes any keeper can vanish, tests each one on a schedule, and keeps at least 2. A keeper can lie about holding the data; challenges on random ranges catch that. A keeper never opens a port, so offering space does not expose the keeper's computer.

## Questions for a lawyer, not answered here

Listed in `DECISIONS.md`: a host's or keeper's duty about illegal material they cannot see; photos of other people, including children, in a holder's archive; what a company, community or municipal host owes the people it holds data for under PIPEDA and provincial law; and estates.
