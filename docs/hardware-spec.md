# Hardware for a Photo Box

For a person choosing or building a machine to host a Box. Prices are left out on purpose; they change too fast.

## What Photo Box itself needs (measured)

Measured on 2026-11-30 on a Windows 11 PC (AMD Ryzen 9 7950X, 64 GB, NVMe disk) with Photo Box 0.1.0, uploading 100 photos of 12 megapixels (4.2 MB each, about the size of a phone photo) over the machine's own network connection. Run it again on any machine with `python tools/measure.py --photos 100`.

| Measure | Result | What it means |
| --- | --- | --- |
| Memory used by the Box | 34 MB idle, 134 MB at the most while uploading and making viewing copies | Photo Box itself is light. Memory is for the operating system and, later, a local model |
| Upload speed | 35 MB per second, one person uploading | A home network or phone Wi-Fi will usually be slower than this, so the network sets the pace |
| Viewing copies | 0.165 seconds per photo, 0.28 GB per 1,000 photos | About 7 per cent on top of the originals |
| Index and lists | 0.03 GB per 1,000 photos | Small |
| Check (reading every file) | 1,317 MB per second from this NVMe disk | 100 GB in under 2 minutes here |
| SHA-256 on this processor | 2,566 MB per second | The processor is never the limit; the disk is |

**Time to check 100 GB**, estimated from the disk's reading speed:

| Disk | Typical reading speed | 100 GB | 1 TB |
| --- | --- | --- | --- |
| NVMe solid state | 1,500 MB/s or more | about 1 minute | about 11 minutes |
| SATA solid state | 500 MB/s | about 3 minutes | about 35 minutes |
| Hard disk (one, or a mirror of 2) | 150 MB/s | about 11 minutes | about 2 hours |

A weekly check on a hard disk mirror of 1 TB takes about 2 hours, which is fine for a machine that is always on.

## Three kinds of Box

| Use | Processor | Memory | Disks | Also |
| --- | --- | --- | --- | --- |
| **Family Box**: photos, about 10 accounts | 4 cores, 2017 or newer (any desktop or mini PC from the last 8 years) | 8 GB is enough for Photo Box; 16 GB is comfortable | A small solid state disk for the system; 2 matching hard disks as a mirror for the archives | Wired network, a battery backup (UPS), always on, sleep switched off |
| **Family Box with a small local model** (phase 7) | 6 to 8 cores | 32 GB | As above | A graphics card with 12 GB of memory or more |
| **Community or municipal Box** | 8 cores or more | 64 GB or more, error-correcting memory if the board supports it | 4 disks or more, arranged to survive 2 failing at once | 24 GB of graphics memory or more, or a unified-memory machine; a keeper off site (phase 4) |

Notes:

- **Mirror**: 2 disks holding the same data, so one can fail without loss. On Windows, Storage Spaces ("two-way mirror") does this. A mirror is not a backup: a mistake or a fire takes both disks. The goal is 3 copies, on 2 kinds of storage, 1 of them off site.
- **Error-correcting memory (ECC)** catches memory errors that could otherwise damage a file as it is written. Worth having for a community Box.
- **Battery backup (UPS)** lets the machine shut down cleanly in a power cut. Photo Box survives a cut without losing a stored file, but disks and the operating system prefer not to.
- **Full-disk encryption** (BitLocker on Windows) protects open accounts if the machine is stolen. Recommended until sealed accounts exist.

## How much disk

**Usable space needed = total storage promised ÷ 0.85**, because a Box promises at most 85 per cent of what it is given.

Then add about 7 per cent for viewing copies (they do not count against anyone's allotment) and room for the system.

| Accounts × space each | Promised | Give the Box at least | Disks for a mirror |
| --- | --- | --- | --- |
| 5 × 50 GB | 250 GB | 295 GB | 2 × 500 GB |
| 10 × 100 GB | 1,000 GB | 1,180 GB | 2 × 2 TB |
| 20 × 100 GB | 2,000 GB | 2,360 GB | 2 × 4 TB |
| 50 × 200 GB | 10 TB | 11.8 TB | 4 or more disks, able to lose 2 |

100 GB holds about 25,000 phone photos of 4 MB, or about 15 to 25 hours of phone video at 1080p (it depends on the phone).

Replace disks about every 5 years. The Box reminds the host when the disk it was told about turns 5.

## A machine that sleeps

A Box on a laptop, or on a desktop that sleeps, works but is not ready when people need it, and the weekly check may not run. Photo Box does not change power settings. The health page says when a check is overdue. Turn off sleep on a Box machine (Windows: Settings, System, Power, Screen and sleep, When plugged in, put my device to sleep after: Never).

## The first target

Photo Box 0.1.0 is built and tested on Windows 11 with Python 3.12. Mac, Linux and NAS builds come in phase 8. Most hosts will build or choose a machine to suit their needs; the table above is what to aim for.
