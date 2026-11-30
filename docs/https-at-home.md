# HTTPS at home

**Decision (2026-11-30): option A, the Box makes its own certificates. Built in Photo Box 0.2.0.** Options B and C below stay possible later as conveniences a host can choose, never as requirements.

## The problem

A browser lets a page use its encryption functions (Web Crypto) only on a secure address: an address starting with `https://`, or the machine itself as `localhost`. Sealed accounts (phase 2) seal each photo on the holder's phone with those functions. So a phone that reaches the Box at a plain home network address, such as `http://192.168.1.75:8791`, could not seal anything.

There is a second reason. On plain `http://`, passphrases and photos cross the home network unprotected. Anyone else on that Wi-Fi with the right tools could read them. A free public download cannot ship that way.

A certificate is what makes `https://` work: a small file that proves to the browser that the address really is the Box. The 3 ways below differ in where that certificate comes from.

## What is built (option A)

Start the Box with `--home`:

```
python photobox.py serve --home --root D:\PhotoBox
```

The Box then listens in 3 places:

| Address | What | Who uses it |
| --- | --- | --- |
| `http://localhost:8791` | The Box, plain | The host, on the Box's own computer. Plain is safe here: nothing leaves the machine, and browsers treat `localhost` as secure |
| `https://<home address>:8791` | The Box, encrypted (TLS 1.2 or newer) | Phones and other computers on the home network |
| `http://<home address>:8790` | The phone setup page | A device that has not trusted the Box yet. It offers only the page and the certificate to download. No sign-in, no calls, no photos |

The home address is found on its own (the address this computer uses on its network). `--bind <address>` sets it by hand. Only home network addresses are accepted: 10.x, 172.16 to 31.x, 192.168.x, 100.64 to 127.x (Tailscale and similar), 169.254.x and the IPv6 equivalents.

**The home signer.** The first time, the Box makes its own small certificate authority, the home signer (`keys/home-signer.crt` and `.key`, EC P-256, 10 years). It is named after the computer, so a person with 2 Boxes can tell them apart. It is limited by **name constraints**: it can only vouch for the home network addresses above and the name `localhost`. If its key were ever stolen, it still could not be used to pretend to be a bank or any website on the internet. A test makes the signer sign a certificate for `bank.example.com` and for a public address and proves both are rejected.

**The Box's certificate** (`keys/home-server.crt`) is made by the home signer for the home address, `127.0.0.1` and `localhost`. It lasts 397 days (Apple devices refuse longer ones) and renews itself on start when 30 days are left, or when the router gives the computer a new address. Phones keep trusting the Box through a renewal, because the signer stays the same (tested).

**Cookies** on the encrypted side carry the `Secure` flag, so a browser never sends them over plain HTTP.

**Setting up a new Box** is refused on the home network side; it happens at `http://localhost` on the Box's own computer.

## What a person does

**The host**, once:

1. Starts the Box with `--home`. The window prints the 2 addresses and a 4-group code, for example `4F2A 9C1B 77D0 E3A5`.
2. Sends each person 2 links: the phone setup page (`http://<home address>:8790/`) and their invitation. The host console shows both, and the code, under Phones and other computers.

**Each person, once per device:**

1. Opens the phone setup page and taps Download the certificate.
2. Installs it, following the steps on the page for Android, iPhone or iPad, Windows or Mac:
   - Android (Pixel and most others): Settings, Security and privacy, More security settings, Encryption and credentials, Install a certificate, CA certificate, Install anyway, then the downloaded file.
   - iPhone or iPad: download in Safari and allow the profile; Settings, Profile Downloaded, Install; then Settings, General, About, Certificate Trust Settings, turn it on.
   - Windows: open the file, Install Certificate, Local Machine, Trusted Root Certification Authorities. Firefox keeps its own list: Settings, Privacy and Security, View Certificates, Authorities, Import.
   - Mac: open the file into the System keychain, then set it to Always Trust.
3. Compares the code on the page with the code on the host's screen. They must match.
4. Opens the invitation link. No warning appears.

**Why compare a code.** The setup page and the certificate travel without encryption, because the device does not trust the Box yet. Someone else on the Wi-Fi could, in principle, swap in their own certificate. The code is the first 16 characters of the certificate's SHA-256 fingerprint; a swapped certificate shows a different code.

**Not walked yet.** These steps are written from each system's current menus but have not been walked on a real phone. The first person to try them should note any step that differs, and the page should be corrected.

## The other 2 ways, kept for later

### Option B: a small naming service gives each Box a real certificate

A small service gives each Box a name such as `martin-family.boxes.example.ca` that points to the Box's home address, and the Box gets a real certificate for it from Let's Encrypt (free, automatic) using a DNS check the service answers on its behalf.

- Good: nothing for families to install.
- Hard: someone has to run the service for as long as Boxes exist (a central piece in a design meant to have none); if it stops, certificates stop renewing within 90 days. It places a US certificate authority in the chain. Needs an ACME client, which is a new dependency or a long piece of code.
- Fit: a possible convenience on top of option A, run by map.ca or a co-operative, chosen by a host at set-up.

### Option C: all access goes through a tunnel

The Box connects outward to a tunnel (a commercial one, or a self-run relay with WireGuard) that gives it a public `https://` address.

- Good: also solves reaching the Box from outside the home (phase 5).
- Hard: every photo travels out and back, even inside the house; a commercial tunnel company terminates the encryption and could see photos in open accounts; it depends on the internet being up.
- Fit: a candidate for phase 5 (reach from outside the home), with sealed accounts, and preferably self-run.

## Side by side

| | A: own certificates (built) | B: naming service | C: tunnel |
| --- | --- | --- | --- |
| Steps for a person | Install a certificate on each device, once | None | None |
| Needs the internet at home | No | For renewals only | Always |
| Outside service | None | Naming service + Let's Encrypt | Tunnel company or own relay |
| Sees photos | No one | No one | The tunnel company, for open accounts |
| Also gives access from outside the home | No (Tailscale-style addresses work) | No | Yes |
| Fits "no central server" | Fully | Mostly | Least, unless self-run |
