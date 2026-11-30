# HTTPS at home: 3 ways, for the owner to choose

## The problem

A browser lets a page use its encryption functions (Web Crypto) only on a secure address: an address starting with `https://`, or the machine itself as `localhost`. Sealed accounts (phase 2) seal each photo on the holder's phone with those functions. So a phone that reaches the Box at a plain home network address, such as `http://192.168.1.75:8791`, cannot seal anything.

There is a second reason. On plain `http://`, passphrases and photos cross the home network unprotected. Anyone else on that Wi-Fi with the right tools can read them. A free public download cannot ship that way.

In version 0.1.0, Photo Box answers `http://` only. It is tested on `localhost`. When started on the home network it says, on the set-up screen and on the health page, that passphrases travel without encryption.

A certificate is what makes `https://` work: a small file that proves to the browser that the address really is the Box. The 3 ways below differ in where that certificate comes from.

## Option A: the Box makes its own certificates

The Box creates its own small certificate authority (a private "signer") when it is set up, and signs a certificate for its own home network address. Each phone and computer installs the Box's signer once.

**What the host does**

1. Set up the Box as now.
2. Click "Let phones in". The Box makes its signer and its certificate and starts answering on `https://<home address>:8791`.
3. Print or show the page with a QR code for each person.

**What a holder does, once per device**

1. Scan the QR code. The phone downloads the Box's signer.
2. On an iPhone: Settings, General, VPN and Device Management, install it; then Settings, General, About, Certificate Trust Settings, turn it on. On Android: Settings, Security, Encryption and credentials, Install a certificate, CA certificate. On Windows: double-click, Install Certificate, Local Machine, Trusted Root Certification Authorities.
3. Open the Box's address. No warning appears.

**Depends on:** nothing outside the home. The `cryptography` package can make the certificates.

**Good:** fully independent. No outside service, no account, works with no internet.

**Hard:** the install steps are the hardest thing anyone would do with Photo Box, they differ on every device, and they change with phone updates. A signer installed on a phone can, in principle, vouch for any website; the Box's signer must be limited to the Box's own name ("name constraints") and its private key protected, or a stolen key becomes a serious risk to everyone who installed it. The home network address can change when the router restarts, which breaks the certificate unless the router keeps the address fixed.

## Option B: a small naming service gives each Box a real certificate

A small service, run by someone (map.ca, the Photo Box project, or a co-operative), gives each Box a name such as `martin-family.boxes.example.ca` that points to the Box's home network address. The Box gets a real certificate for that name from Let's Encrypt (free, automatic), using a DNS check the naming service answers on its behalf.

**What the host does**

1. During set-up, choose a name.
2. The Box registers it with the naming service and gets its certificate. It renews it every 60 to 90 days on its own.

**What a holder does**

1. Open `https://martin-family.boxes.example.ca:8791` on a phone at home. Nothing to install.

**Depends on:** the naming service, a domain name, and Let's Encrypt (a US non-profit). The naming service sees each Box's name and home network address. It never sees photos, passphrases or traffic, because traffic stays inside the home.

**Good:** by far the easiest for families. Works on every phone with no steps.

**Hard:** someone has to run the naming service for as long as Boxes exist, which is a central piece in a design meant to have none. If it stops, certificates stop renewing within 90 days and phones see warnings. Mitigation: the Box can fall back to option A, and the protocol can let a host point to a different naming service. It also places a US certificate authority in the chain; there is no Canadian equivalent that issues free certificates automatically today (worth checking before choosing).

## Option C: all access goes through a tunnel

The Box connects outward to a tunnel service (for example Cloudflare Tunnel, or a self-run relay such as a small VPS with WireGuard), which gives it a public `https://` address. Phones reach the Box through the tunnel, at home or away.

**What the host does**

1. Sign up with the tunnel service, or run a relay.
2. Paste a token into the Box. The Box keeps the tunnel open.

**What a holder does**

1. Open the Box's address from anywhere. Nothing to install.

**Depends on:** the tunnel service, and the host's internet connection being up even for use inside the home.

**Good:** also solves reaching the Box from outside the home (phase 5) in the same step. Easy for holders.

**Hard:** every photo travels out to the tunnel service and back, even between 2 devices in the same house. With a commercial tunnel, that company terminates the encryption and could in principle see traffic; for sealed accounts it would see only sealed bytes, but for open accounts it sees photos. It is a foreign company for most choices. A self-run relay avoids that but needs a server and someone to keep it.

## Side by side

| | A: own certificates | B: naming service | C: tunnel |
| --- | --- | --- | --- |
| Steps for a holder | Install a signer on each device | None | None |
| Needs the internet at home | No | For renewals only | Always |
| Outside service | None | Naming service + Let's Encrypt | Tunnel company or own relay |
| Sees photos | No one | No one | The tunnel company, for open accounts |
| Also gives access from outside the home | No | No | Yes |
| Fits "no central server" | Fully | Mostly (one small central piece) | Least, unless self-run |

## What the code needs in each case

- All 3: the Box keeps answering `http://localhost` for the host's own machine; cookies get the `Secure` flag on `https://`; the Host check allows the chosen name.
- A: certificate authority creation, name constraints, renewal when the address changes, the QR page, an encrypted signer key.
- B: registration and DNS check calls to the naming service, Let's Encrypt (ACME) client code. Writing an ACME client with the standard library is possible but long; a library would be a new dependency.
- C: a tunnel client is usually a separate program the host installs (a new dependency outside Python), or WireGuard.

This is the owner's decision. It has to be made before phase 2, because sealing on a phone depends on it. A combination is possible: B or C as the easy path, A as the path with no outside service, chosen at set-up.
