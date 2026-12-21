<p align="center">
  <img src="https://raw.githubusercontent.com/SyntaxSouq/ShadowShift/main/assets/logo.png" alt="ShadowShift" width="140" />
</p>

<h1 align="center">ShadowShift</h1>

<p align="center">
  <strong>Rotate on purpose. Verify before you trust it.</strong><br/>
  Scheduled Tor circuit rotation for Linux — for testing your own Tor setup and privacy research.
</p>

<p align="center">
  <a href="LICENSE"><img alt="License" src="https://img.shields.io/badge/license-MIT-blue.svg"></a>
  <a href="https://pypi.org/project/shadowshift/"><img alt="PyPI" src="https://img.shields.io/pypi/v/shadowshift.svg"></a>
  <a href="https://pypi.org/project/shadowshift/"><img alt="Python" src="https://img.shields.io/pypi/pyversions/shadowshift.svg"></a>
  <a href="https://github.com/SyntaxSouq/ShadowShift/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/SyntaxSouq/ShadowShift/actions/workflows/ci.yml/badge.svg"></a>
  <img alt="Platform" src="https://img.shields.io/badge/platform-Linux-informational.svg">
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/SyntaxSouq/ShadowShift/main/assets/demo.gif" alt="ShadowShift demo — proxy setup, three Tor exit rotations, then a TraceZero verification scan" width="820">
  <br><em>Sanitized demo: all addresses are RFC 5737 documentation IPs; the TraceZero line is illustrative.</em>
</p>

---

ShadowShift asks your local Tor daemon for a new circuit (`SIGNAL NEWNYM`) on a
fixed interval, points your desktop's proxy settings at Tor's SOCKS port, and
logs every exit change. It is a small, auditable set of shell scripts with a
dependency-free Python wrapper.

> **Rotation is not unlinkability.** A new exit IP does not change your TLS
> fingerprint, HTTP headers, cookies or browser fingerprint. Pair ShadowShift
> with [TraceZero](https://github.com/SyntaxSouq/TraceZero) to measure what
> actually changed — see [Rotation ≠ unlinkability](#rotation--unlinkability).

## TL;DR

```bash
pipx install shadowshift        # or: uv tool install shadowshift
sudo shadowshift setup          # install tor/curl/jq/xxd/nc, configure Tor, deploy the systemd unit
sudo shadowshift run 15         # request a new circuit every 15 s
```

## What it does

| Feature | Details |
|---------|---------|
| **Scheduled circuit rotation** | Authenticates to the Tor ControlPort with the cookie and sends `SIGNAL NEWNYM` every *N* seconds. |
| **One-shot rotation** | `shadowshift rotate` requests a single new identity as your own user (no `sudo`, no proxy changes) over the control port or `/run/tor/control` socket — used by TraceZero's `--rotate`. |
| **Desktop proxy wiring** | Sets the SOCKS proxy (`127.0.0.1:9050`) via `gsettings` (GNOME, Cinnamon, MATE, Xfce) or `kwriteconfig5` (KDE), and reverts it on exit or `shadowshift stop`. |
| **Exit visibility** | Logs each new exit IP (from `check.torproject.org`) to the terminal and `/var/log/shadowshift.log`. |
| **Service mode** | Optional `systemd` unit for background rotation. |
| **Desktop control** | The [ShadowShift GNOME extension](https://github.com/SyntaxSouq/Gnome-Extensions) shows Tor status and requests a new identity from the top panel. |

## Why it exists

| Approach | Scheduled rotation | Desktop proxy setup | Logs exit changes | Verifies unlinkability |
|----------|:------------------:|:-------------------:|:-----------------:|:----------------------:|
| Tor Browser "New Identity" | ❌ manual | n/a (own browser) | ❌ | ❌ |
| `MaxCircuitDirtiness` in `torrc` | ⚠️ coarse | ❌ | ❌ | ❌ |
| Ad-hoc `NEWNYM` cron scripts | ✅ | ❌ | ⚠️ | ❌ |
| **ShadowShift** | ✅ | ✅ | ✅ | ➡️ via [TraceZero](https://github.com/SyntaxSouq/TraceZero) |

## Install

**Requirements:** Linux (Debian/Ubuntu, Arch, Fedora and derivatives), `sudo`, and an
internet connection. The `setup` step installs `tor`, `curl`, `jq`, `xxd` and `nc` for you.

If the `pipx` command below is not found, install it once (Debian/Ubuntu) and reopen the
terminal: `sudo apt update && sudo apt install -y pipx && pipx ensurepath`.

### Option A — from PyPI (recommended, easiest)

```bash
pipx install shadowshift        # or: uv tool install shadowshift / pip install --user shadowshift
sudo shadowshift setup          # installs tor and the systemd service
sudo shadowshift run            # start rotating; Ctrl+C to stop
```

The PyPI package is a thin, dependency-free Python wrapper around the shell scripts in
this repository. A Homebrew tap is not planned (Linux-only tool).

### Option B — from a clone

```bash
sudo apt update && sudo apt install -y git   # only if git is missing
git clone https://github.com/SyntaxSouq/ShadowShift.git
cd ShadowShift
sudo ./setup.sh
```

## Usage

```bash
sudo shadowshift run          # prompts for the interval (default 10 s)
sudo shadowshift run 15       # new circuit every 15 seconds
sudo shadowshift status       # current exit IP through the Tor SOCKS proxy
sudo shadowshift stop         # revert the desktop proxy settings
shadowshift rotate            # one new identity, no sudo (needs access to Tor's control cookie)
shadowshift version
```

`rotate` autodetects the control socket and cookie; override with
`--host 127.0.0.1 --port 9051`, `--host unix:/run/tor/control` or
`--cookie PATH`. If it reports a permission error, add your user to the Tor
group (Debian/Ubuntu: `sudo usermod -aG debian-tor $USER`) and log in again.

`run`, `status` and `stop` re-execute themselves through `sudo` when launched
interactively; in non-interactive shells they ask you to prepend `sudo`. From a
clone the equivalent is `sudo ./shadowshift.sh [interval|--status|--stop]`.

**Choosing an interval.** Tor rate-limits `NEWNYM` to roughly one every 10
seconds and only applies the new circuit to *new* connections; long-lived
streams keep their exit. Use an interval of **10 seconds or more** — shorter
values just queue signals.

### Service mode

```bash
systemctl status shadowshift.service
sudo systemctl start shadowshift.service
sudo systemctl stop shadowshift.service
tail -f /var/log/shadowshift.log
```

### Check that a browser really uses Tor

[`playwright_example.js`](playwright_example.js) launches Chromium through the
SOCKS proxy and prints the exit IP reported by `check.torproject.org`, a quick
way to confirm your own test browser is routed through Tor:

```javascript
const browser = await chromium.launch({ proxy: { server: 'socks5://127.0.0.1:9050' } });
```

## Rotation ≠ unlinkability

Changing the exit IP only changes *one* vector. Anything that stays constant
across circuits — the TLS ClientHello (JA3/JA4), HTTP header order and
`Accept-Language`, cookies, browser and canvas fingerprints, DNS configuration
— lets an observer link your sessions anyway.

```bash
sudo shadowshift run 15 &
tracezero scan --profile tor --persist   # repeat after a few rotations
```

[TraceZero](https://github.com/SyntaxSouq/TraceZero) correlates those scans and
shows a linkability score plus the exact vectors that stayed the same.

## Privacy & ethics

- **Defensive scope.** ShadowShift is for testing your own Tor configuration,
  privacy research and learning how Tor circuits behave. Do not use it to evade
  rate limits, bans or terms of service of sites you visit.
- **Be kind to the Tor network.** Rotating far more often than you need adds
  load for volunteer relay operators; prefer longer intervals.
- **No telemetry.** The only outbound requests are Tor itself and the exit-IP
  check against `check.torproject.org`.
- **Privilege boundary.** `setup`, `run`, `status` and `stop` use `sudo`;
  `rotate` only needs your user's access to the Tor control socket and cookie.
  Read the scripts before running them.

ShadowShift is not affiliated with the Tor Project.

## Stack context

ShadowShift is the **Rotate** stage of a small defensive privacy stack —
*Rotate → Automate → Verify → Prevent*:

| Stage | Project | Role |
|-------|---------|------|
| **Rotate** | **ShadowShift** *(this repo)* | Scheduled Tor circuit rotation |
| Automate | [gnome-extensions](https://github.com/SyntaxSouq/Gnome-Extensions) · [CommitPrint Action](https://github.com/SyntaxSouq/CommitPrint) | Desktop control and CI audits |
| Verify | [TraceZero](https://github.com/SyntaxSouq/TraceZero) · [CommitPrint](https://github.com/SyntaxSouq/CommitPrint) · [Unvoice](https://github.com/SyntaxSouq/Unvoice) | Network, git-metadata and writing-style linkability |
| Prevent | ClipSentry · TunnelGuard | *Roadmap* |

## Roadmap

- [x] `shadowshift rotate` — one-shot rotation for scripts and TraceZero's `--rotate` (v2.0.1).
- [ ] Custom SOCKS / ControlPort settings for `run` (non-default Tor instances).
- [ ] Docker image for isolated test environments.
- [ ] Optional TraceZero scan after each rotation.

## Contributing

1. Fork the project and create a branch (`git checkout -b feature/my-change`).
2. Run the checks: `ruff check src tests`, `python -m unittest discover -s tests`,
   and `shellcheck *.sh`.
3. Open a pull request describing the change.

## License

MIT. See [LICENSE](LICENSE).
