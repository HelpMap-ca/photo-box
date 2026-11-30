# Photo Box

A Photo Box is a small server that a person, a company or a community runs on hardware they own. The host gives storage to family, friends and people in their network. Each person gets a private archive for their photos and videos on the host's disks. Nothing is sent to an outside company.

Version 0.1.0 is the first build: one Box on a Windows PC, open accounts, sample photos only. It is not yet ready for a family's real photos: there is no second copy, and on a home network passphrases travel without encryption. See `docs/DECISIONS.md`.

Licence: not chosen yet.

## Start a Box

Needs Python 3.12 with the `cryptography` and `Pillow` packages, and ffmpeg for video (all already on the development PC).

```
python photobox.py serve --root D:\PhotoBox
```

Then open http://localhost:8791/ on the same computer and set up the Box. To let phones on the home network in, add `--bind` and this computer's home network address (read the warning it prints).

Other commands:

```
python photobox.py check   --root FOLDER    read every file and the signed record now
python photobox.py rebuild --root FOLDER    rebuild the index from the folders
```

## Tests

```
python -m unittest discover -s tests -t .     33 tests, about 10 seconds
python tests/run_browser_walk.py              the screens in a phone-sized browser (Edge or Chrome, and Node), with screenshots into docs/screens
python tools/measure.py --photos 100          measure this machine for docs/hardware-spec.md
```

`tests/test_walkthrough.py` walks the whole path over HTTP against a real server: set up, invite 2 adults and a child, accept terms, upload photos and a video in pieces with a resume, refuse an upload past the allotment, share an album, fail to read an unshared photo, look at the child's photos as host and see the record on the child's side, fail to look at an adult's, change terms from both sides, take out an archive and check it with both scripts in a folder with no Photo Box code, damage 1 byte and see the check name it, then rebuild the index from the folders and get the same state back.

## Layout

```
photobox.py               start and look after a Box
photobox/core/            the Box core: accounts, terms, storage, statements, health, take-out (no photo code)
photobox/apps/photos/     the Photos application
web/                      the screens: plain HTML, CSS and JavaScript, nothing from outside
tools/verify.py, .mjs     the check scripts every take-out carries
tools/make_test_media.py  sample photos and a video, all drawn by the script
tools/measure.py          hardware measurements
tests/                    unit tests, the walk-through, the browser walk
docs/                     the protocol and the Phase 0 documents
```

## Documents

- `docs/protocol-1.md`: what is stored, what is signed, every call
- `docs/application-contract.md`: how Photos and later applications sit on the core
- `docs/threat-model.md`: who could harm whom, and what stops them
- `docs/crypto.md`: every method and parameter, for an outside reviewer
- `docs/https-at-home.md`: 3 ways to secure the home network, for the owner to choose
- `docs/hardware-spec.md`: what machine to build, with measured figures
- `docs/retirement-plan.md`: what happens when someone stops, for families
- `docs/house-rules-draft.md`: one page between host and holders, for a lawyer
- `docs/DECISIONS.md`: every open choice and legal question
- `docs/screens/`: every screen at phone and desktop width
