# Decisions

Every choice made in this build that the owner has not ruled on, and every question that is legal rather than technical. The owner's rulings of 2026-11-30 are at the end for reference.

## Waiting for the owner

### Still open

1. **The Downloadable signing key** (map.ca ADR 0073) is still a placeholder. The public release (phase 5) needs it.
2. **Phase 2 (sealed accounts)** starts after the owner has walked the phone setup page on a real phone.

### Decided by the owner, second round (2026-11-30)

- **HTTPS at home: option A**, "proceed with your recommendations". The Box makes its own certificates, limited by name constraints to home network addresses and `localhost`. Built in 0.2.0; see `https-at-home.md`. Options B (naming service) and C (tunnel) stay possible later as conveniences, not as requirements. The steps on a real phone have not been walked yet.
- **Published** as a public repository: https://github.com/HelpMap-ca/photo-box (2026-11-30).
- **Licence: free software, AGPL-3.0-or-later.** This follows the owner's standing ruling for his projects: one copyleft, share-alike licence across everything, free to use and build from. Every Box serves its own source at `/pb/1/source` (AGPL section 13).
- **The name: a descriptive phrase is fine.** "Photo Box" is used as a plain description of what it is, written as 2 words, never as a brand or trademark. No trademark check is planned.
- **The choices listed below** were accepted as recommended.

### Choices made in this build, open to change

5. **Host view defaults.** On for a child's account, off for an adult's unless the adult agrees. (Recommended in the brief, set this way.)
6. **What a logged view writes.** One statement when the view opens (it lasts 30 minutes), and one for each photo or video opened at full size. Small grid pictures inside an open view are covered by the first statement, so the record does not fill with one line per thumbnail. If the owner wants a line per thumbnail, it is a one-line change.
7. **What other people see of a shared album.** Viewing copies only: never the original, the file name or the location flag. The owner can still download their own originals.
8. **Video viewing copies.** A video is repackaged as MP4 without its metadata (picture and sound copied as they are, not converted) so that location data in the file is not passed on. A video that cannot be repackaged has no viewing copy and plays for nobody in the browser; the owner can still download it.
9. **Readiness shown to everyone.** The brief says health and readiness are shown to everyone. Built: every holder sees the Box's health and their own readiness; the host sees every holder's readiness. A holder does not see whether another holder has named a successor. Reason: that is personal. Easy to widen if the owner prefers.
10. **Allotment inside the terms.** The brief lists `terms` and `allotment` as separate statements. Built: the allotment is a field of the terms, so it can never change without both sides. There is no separate `allotment` statement.
11. **A child's own rights.** A child can make a take-out of their own photos. Only the guardian can name the child's successor or accept changes to the child's terms. Hand-over is recorded as a date, not as an age, so the Box never stores a child's birth date.
12. **Whether a co-host can act as host in version 0.1.0.** No. The co-host is named and shown; the takeover comes in phase 3 with the recovery sheet.
13. **No deleting in version 0.1.0.** A holder can hide a photo from their timeline (it stays in the archive and in take-outs) but cannot delete it. Deleting needs the person, the wait and the receipt from the retirement plan, which come in phase 3.
14. **Storage limits.** One file can be at most 64 GB. A piece is at most 8 MB. A Box needs at least 0.05 GB. An allotment is at least 1 MB.
15. **Take-outs stay on the Box 7 days**, then are removed. They are made with no compression (photos and videos are already compressed), which makes them fast.
16. **Weekly checks** by default. The host can choose 1 to 90 days.
17. **Sign-in limit.** 5 wrong tries in 15 minutes per address and per name, then a wait. The count resets if the Box restarts.
18. **The Box key is stored unencrypted**, protected by the operating system account. Options: encrypt it under a host passphrase (the Box then cannot restart on its own after a power cut), or use Windows' own protection (DPAPI). Key rotation is not built.
19. **Ports.** 8791 for the Box: plain on `127.0.0.1` for the host's own computer, and HTTPS on the home network address when started with `--home`. 8790 for the plain phone setup page (only with `--home`). Set-up of a new Box is refused on the home network side; it happens at http://localhost on the Box's own machine.
23. **The home signer's key is stored unencrypted** in `keys/`, like the Box key, so the Box can renew its certificate unattended. Name constraints limit what a stolen copy could do (only home network addresses and `localhost`, tested).
24. **The home signer is named after the computer** ("Photo Box home signer, <computer name>"), so a person can tell 2 Boxes apart in their phone's certificate list. It lasts 10 years; the Box's own certificate lasts 397 days and renews itself 30 days before it ends or when the home address changes.
20. **Where the code lives.** Its own folder and git repository, separate from any other suite, running as its own program with its own sign-in. Committed locally, not pushed anywhere.
21. **Measured hardware figures** replace the brief's starting figures where they differ: Photo Box needs far less memory than the brief assumed (134 MB at the most), so the family row now says 8 GB is enough, 16 GB comfortable.

## Questions for a lawyer

From `house-rules-draft.md` and `threat-model.md`:

1. Is a family Box a contract, a gift or neither, and what does the host owe the holders?
2. Does privacy law (PIPEDA, Quebec's Law 25, provincial PIPA) apply to a family host? What changes for a company, community group or municipality? (Those hosts stay switched off until this is answered.)
3. A host's or keeper's duty about illegal material they cannot see, or choose not to look at, including in sealed accounts and in sealed bytes held for strangers.
4. Photos of other people, including children outside the Box: what a holder can keep and must remove on request.
5. Estates: whether a successor named in the Box carries weight with an executor, and what proof the release should need.
6. Children: whether a guardian's acceptance is enough, when a child can accept their own terms, and disagreements at hand-over.
7. Members paid for space or computing they give to people outside their family.
8. Liability of a family host for loss after a disk failure.
9. The signed record as evidence in a dispute.

## The owner's rulings, 2026-11-30

- "Retirement plan" means the plan for the day someone stops: the host dies or closes the Box, the hardware fails, a holder leaves or dies.
- Both the open model and the sealed model are built. Which applies to an account is mutual, through the account terms.
- In an open account the host has a screen to view the holder's archive. Every use is logged and shown to the holder. Each application gets its own defined pathway.
- One switch, "Turn on all security", seals a holder's whole profile; greyed out on a child's account. High-confidence pathways for ordinary people.
- Standalone, free, on Downloadable.ca. Windows PC first, everything eventually, with a hardware specification.
- Connecting to the map requires a map.ca membership and the host's approval.
- Backup on other machines is opt-in: a computer offers a set amount of storage that is encrypted and hidden.
- Later: space for people outside the family who cannot afford their own, possibly compensated; the gateway to local models and information sets.
