# The application contract

Photo Box has 2 layers.

- **The Box core** (`photobox/core/`) keeps accounts, terms, allotments, storage, fingerprints, the statement log, health, take-out and, later, keepers. Nothing in the core assumes the files are photos.
- **Applications** (`photobox/apps/<id>/`) sit on the core and add meaning. Photos is the first. Later ones include a library of documents and information sets a host publishes to its members, a local model that answers questions over that library on the Box's own hardware, and small databases.

A test (`tests/test_core.py`, `test_core_never_imports_an_application`) fails if any file in the core imports an application. Applications are handed to the Box when it starts (`photobox.py` does this through `photobox.apps.default_apps()`).

## What an application declares

Every application is a subclass of `photobox.core.apps.Application` and fills in these, in plain words, because they are shown to people:

| Field | What it says | Photos says |
| --- | --- | --- |
| `id`, `name`, `version` | Who it is | `photos`, Photos, 0.1.0 |
| `stores` | What it keeps in an archive | Photos and videos, the date each was taken, captions, and albums |
| `host_pathway` | What the host can see of it in an open account when the terms allow viewing | Sizes and counts always. With the terms' agreement, a logged view of the timeline and albums made of viewing copies; each full-size open is logged. Never originals, file names or location |
| `sealed_meaning` | What "sealed" will mean for it | Everything sealed on the holder's device before upload; the host sees counts and space only |

These appear in the Box descriptor and on the Box page that every holder can read. A host pathway is a promise: the application's code must not show the host more than it says.

## What an application can do

| Hook | When | Rules |
| --- | --- | --- |
| `init_db(db)` | The Box opens | Create its own index tables, each named with its id as a prefix (`photos_items`) |
| `start(box)`, `stop()` | The Box opens and closes | Start and stop background work |
| `routes()` | The server starts | Calls under `/pb/1/<id>/`. Each says `user` or `host`. Handlers get `(request, box, **parts)` |
| `inspect(path, name, hint)` | A file has arrived, before it is placed | Return `{"placed_on": "YYYY-MM-DD", "meta": {...}}` or None. Read only. Never change the file |
| `on_file_added(box, account, file, meta)` | The file is stored and verified | Index it, queue viewing copies, append to its own meta |
| `grants(box, viewer, owner, sha256)` | Someone other than the owner asks for a viewing copy | True only for a share the owner made. Never covers originals |
| `rebuild(box, account)`, `forget(box)` | The index is rebuilt from the folders | Rebuild everything from the archive alone |

## Rules

1. **The folders are the truth.** An application keeps what matters in `meta/<id>/` inside the holder's archive, through `box.write_meta`, `box.append_meta` and `box.read_meta`. Those calls refresh the tag manifest and the Box's signature, so the check covers application notes too. The index is only a fast copy and must be rebuildable from the archive (tested in `test_walkthrough.py`).
2. **One way to read a file.** Every read of a holder's file goes through `box.need_access(viewer, owner, sha256)`, which answers owner, share, view or no. A logged view (`view`) must call `box.note_full_view` before serving anything at full size. Never serve a holder's file by any other route.
3. **Viewing copies carry no metadata.** No camera details, no location. Photos makes them with Pillow and ffmpeg, and a test proves a viewing copy of a photo with GPS has none.
4. **Statements never carry content.** No names of people, photos, captions or album titles in a statement body. Use ids.
5. **Plain words.** Every message a person can see is a plain sentence that says what to do next.
6. **No outside requests.** An application never contacts anything outside the Box unless a person chose it, item by item.
7. **No new dependencies** without the owner's agreement.

## Photos, as the worked example

- `inspect` reads the date taken with Pillow (EXIF), or with ffprobe for video and HEIC, then the date the device gave the file. It notes whether the original holds a location, so the screens can say so.
- `on_file_added` writes a line to `meta/photos/items.jsonl` and queues 2 viewing copies (480 px and 2,048 px) and, for video, a copy repackaged as MP4 without its metadata (picture and sound copied, not converted).
- Captions and hiding live in `meta/photos/captions.json`. Albums live in `meta/photos/albums.json` with the ids of the people each is shared with.
- `grants` answers yes only when the viewer is in an album's `shared_with` and the file is in that album.

## Building the next applications (phase 7)

A **library** application would keep documents and information sets that a host publishes to the members of a Box. It needs a new idea the core does not have yet: an archive owned by the Box itself (or by a group) rather than by one person. That belongs in a version 2 core change with its own statements (`library-publish`), not inside the application.

A **local model** application would answer questions over the library on the Box's own hardware. Its host pathway must say what it reads. If it reads a holder's archive at all, that is a new kind of access and needs its own term in the account terms and its own logged statement, like a host view.

Both should be written against this contract and a copy of this page, and both start with the same question: what does the host see, and what does the holder see the host doing?
