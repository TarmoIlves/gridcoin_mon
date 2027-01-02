# ⬢ Gridcoin Monitor (`gridcoin_mon`)

[![CI](https://github.com/TarmoIlves/gridcoin_mon/actions/workflows/ci.yml/badge.svg)](https://github.com/TarmoIlves/gridcoin_mon/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.9%2B-blue)
![License: MIT](https://img.shields.io/badge/License-MIT-green)
[![Website & Manual](https://img.shields.io/badge/Docs-projects.tarmoilves.eu-b08cff)](https://projects.tarmoilves.eu/gridcoin/manual/)

A fast, zero-pip-dependency **GTK 4 Desktop GUI** (`gridcoin-gtk`) and **interactive Terminal TUI** (`gridcoin-watch`) for monitoring and controlling local and remote headless `gridcoinresearchd` daemons — with full **Mainnet + Testnet** side-by-side support, **1:1 feature parity**, **100% on-chain analytics**, and **mandatory encrypted OpenSSH tunneling** for remote nodes.

> 🌐 **Website & Gallery:** [projects.tarmoilves.eu/gridcoin](https://projects.tarmoilves.eu/gridcoin/) &middot; 📖 **Full User Manual:** [projects.tarmoilves.eu/gridcoin/manual](https://projects.tarmoilves.eu/gridcoin/manual/) &middot; 📦 **APT Repository:** [projects.tarmoilves.eu/apt](https://projects.tarmoilves.eu/apt/)
>
> Sibling project to [BOINC Monitor (`boinc_mon`)](https://github.com/TarmoIlves/boinc_mon).

---

## Table of Contents

- [Screenshots](#screenshots)
- [Key Features](#key-features)
- [Security Model (Variant B)](#security-model-variant-b)
- [Installation](#installation)
  - [Debian / Ubuntu / Linux Mint (APT Repository or `.deb`)](#debian--ubuntu--linux-mint-apt-repository-or-deb)
  - [Windows x64 (Standalone Installer or Portable ZIP)](#windows-x64-standalone-installer-or-portable-zip)
  - [Linux from Source (`install.sh` or `pipx`)](#linux-from-source-installsh-or-pipx)
- [Quick Start & Offline `--demo` Mode](#quick-start--offline---demo-mode)
- [Remote Server Setup (Encrypted SSH Tunnel)](#remote-server-setup-encrypted-ssh-tunnel)
- [Keyboard Shortcuts](#keyboard-shortcuts)
- [Verification & Testing](#verification--testing)
- [License](#license)

---

## Screenshots

*Captured using built-in offline `--demo` mode (100% synthetic data).*

| GTK 4 Desktop UI (`gridcoin-gtk`) | Terminal TUI (`gridcoin-watch`) |
| :---: | :---: |
| ![GTK 4 Desktop UI](docs/gridcoin_gtk.png) | ![Terminal TUI](docs/gridcoin_watch.png) |

| GTK 4 On-Chain Statistics & Charts (Cairo) | Terminal TUI `btop`-Style Braille Charts |
| :---: | :---: |
| ![GTK 4 On-Chain Statistics](docs/statistics_gtk.png) | ![Terminal TUI Braille Charts](docs/statistics_watch.png) |

<details>
<summary><strong>More Feature Screenshots (Explorer, Mempool, Staking What-If, Delta, Network Health, Chain Feed &amp; Fleet)</strong></summary>

| Live Mempool & Pending MRC (`m`, `dev`) | PoS Staking "What-If" Planner (`C`, `dev`) |
| :---: | :---: |
| ![Live Mempool & Pending MRC](docs/mempool_gtk.png) | ![PoS Staking What-If Planner](docs/staking_whatif_gtk.png) |

| Superblock Daily Delta (`Z`, `dev`) | Network Health, Client Adoption & Consensus (`n`, `dev`) |
| :---: | :---: |
| ![Superblock Daily Delta](docs/superblock_delta_gtk.png) | ![Network Health & Client Adoption](docs/network_health_gtk.png) |

| On-Chain Contract Feed & 24h Supply Telemetry (`c`, `dev`) | CPID Researcher Inspector (Cairo Donut Chart) |
| :---: | :---: |
| ![On-Chain Contract Feed & Supply](docs/chain_feed_gtk.png) | ![CPID Researcher Inspector](docs/cpid_inspector_gtk.png) |

| BOINC Project Explorer & "What-If" RAC Calculator | On-Chain Project History (14/30/60/90 SBs + Trend) |
| :---: | :---: |
| ![BOINC Project Explorer](docs/project_explorer_gtk.png) | ![On-Chain Project History](docs/project_history_gtk.png) |

| Network CPID Leaderboard & Rank | Superblock Analysis & Scraper Convergence |
| :---: | :---: |
| ![Network CPID Leaderboard](docs/superblock_leaderboard_gtk.png) | ![Superblock Analysis](docs/superblock_analysis_gtk.png) |

| Universal Block Explorer (Decoded Contracts) | MRC Fee & Wait-Savings Calculator (Works Locked!) |
| :---: | :---: |
| ![Universal Block Explorer](docs/block_explorer_gtk.png) | ![MRC Fee & Wait-Savings Calculator](docs/mrc_calculator_gtk.png) |

| Network Beacons Explorer (`beaconreport`) | On-Chain Protocol Directives (`listprotocolentries`) |
| :---: | :---: |
| ![Network Beacons Explorer](docs/superblock_beacons_gtk.png) | ![On-Chain Protocol Rules](docs/superblock_protocol_gtk.png) |

| `gridcoinresearch.conf` Editor & Live Addnode Checker | Live Color Theme Previews (Settings) |
| :---: | :---: |
| ![gridcoinresearch.conf Editor](docs/conf_addnodes_gtk.png) | ![Live Color Theme Previews](docs/theme_settings_gtk.png) |

| Multi-Node Fleet Overview (GTK 4) | Multi-Node Fleet Overview (Terminal TUI) |
| :---: | :---: |
| ![Multi-Node Fleet Overview GTK 4](docs/fleet_gtk.png) | ![Multi-Node Fleet Overview TUI](docs/fleet_watch.png) |

</details>

---

## Key Features

- **Dual Frontends with Strict 1:1 Parity:**
  - **GTK 4 Desktop (`gridcoin-gtk`):** Native GTK 4 + Cairo charts, dark themes, HiDPI scaling, system tray icon with **Green / Yellow / Red** live status dot, and native desktop notifications.
  - **Terminal TUI (`gridcoin-watch`):** Responsive ANSI + SGR mouse dashboard (`MIN_BOX_WIDTH = 76`, works cleanly on `80×24` terminals and `tty1`) featuring a **`btop`-style Unicode Braille 2×4 + 24-bit RGB gradient** chart engine with automatic `TERM=linux` fallback.
  - **Unified Launcher (`gridcoin-mon`):** Automatically opens GTK 4 on desktops and falls back to the Terminal TUI on headless/SSH sessions.
- **Wallet, Staking & Coin Control:**
  - Unlock (`Staking Only` default or Full), Lock, Change Passphrase, Encrypt Wallet, Receive addresses with **pure-stdlib QR Code** (Cairo + Unicode `▀▄█`), Send GRC, **Send Many**, **UTXO Health / Consolidation / Coin Control**, Address Book (with one-click save from Transaction Inspector), Sign & Verify Message, Beacon Status (Formatted + Raw JSON) & Advertise, and server-side Backup.
- **BOINC Research, MRC Fee Calculator, Side-Staking & Polls:**
  - Active whitelisted projects, RAC/Magnitude breakdown, superblock age, **GridcoinStats-style Manual Reward Claim (MRC) Fee & Wait-Savings Calculator** (works 100% with a **locked** wallet — auto-fills live pending reward, magnitude & exact days since your last stake/MRC, shows fee %, 80% Foundation / 20% Staker split, net GRC received vs lost, and Now vs `+7d`/`+14d`/`+30d`/`+60d`/`+90d`/`+180d` wait-savings table before dry-run/submit), **Side-Staking** inspector, active & finished **Polls** with cached vote results, **Vote** (`votebyid`), and **Create Poll** (`addpoll`).
- **100% On-Chain Statistics & Analytics Charts (`G` — Zero Local Database):**
  - **1: Earnings (PoS vs Research):** Enriches your stake blocks via `getblock` (`claim.block_subsidy` vs `claim.research_subsidy`) + `magnitude` projections (daily/monthly research rewards, lifetime paid).
  - **2: Staking Frequency:** Actual avg/median/min/max stake intervals vs daemon `expectedtime`.
  - **3: UTXOs & Staking Health:** Mature (>16h) vs Immature histogram, active staking %, cooldown %, next-mature ETA, and dust/concentration health.
  - **4: On-Chain Trends:** Direct historical `superblocks` (**Your CPID Magnitude** & **Active Beacons**) and sampled `getblockbynumber` (**Network Difficulty** & **Magnitude Unit**).
  - **5: BOINC Projects & Live Net Traffic:** Per-project Magnitude & estimated GRC/day (`explainmagnitude × Magnitude Unit`) + live `getnettotals` RX/TX mirror graph.
- **Wallet Safety Alerts & Multi-Node `6: Fleet` Overview:**
  - Real-time safety banner & optional desktop notifications for **wallet left fully Unlocked instead of Staking Only** (with one-click `🔒 Lock Now`), beacon expiring (< 14 days), new stakes earned, pending research threshold, 0 peers, sync stalled, node offline, and **MANDATORY** daemon hard-fork upgrades.
  - Concurrent **`6: Fleet`** tab polling all configured Mainnet + Testnet + remote nodes in parallel while keeping `GRC` and `tGRC` totals strictly separate.
- **Full Mainnet + Testnet Side-by-Side Support:**
  - INI section-aware `gridcoinresearch.conf` (`[main]`/`[test]`) and shared `-datadir` + `testnet/` `.cookie`/`debug.log` discovery, prominent amber `TESTNET` badges, mandatory `ORG` + `CLIENT` columns in Testnet Recent Blocks, and safe detection of source-compiled dev builds.
- **Backend Diagnostics (`i`, `>`, `h`/`#`, `Z` & `F`):**
  - **Universal On-Chain Explorer (`h` / `#`):** O(1) lookup by block height, 64-char block hash or **TxID**, **32-char CPID Researcher Inspector** (`beaconstatus` + `explainmagnitude` with interactive Cairo **Donut Chart**, one-click project drill-down & `14/30/60/90`-SB magnitude history table/chart with OLS linear regression trend + est. GRC/day), **Gridcoin Address → CPID resolution** (`beaconreport`), or **UTC Date binary search** (`YYYY-MM-DD [HH:MM]`), with `← Prev` / `Next →` / `◀ Prev SB` / `Next SB ▶` navigation, decoded block **transactions & Gridcoin contracts** (`getblock ..., true`, no `txindex=1` required, with one-click CPID inspect), and direct `🧱 Inspect Block` jump from any confirmed transaction.
  - **BOINC Project Explorer & On-Chain History (`Research → ℹ` or `Z → Projects`):** Whitelist metadata (GDPR controls, project website link), estimated active CPIDs, `RAC / +1 Mag`, `RAC / +1 GRC/day`, Gridcoin share of total project credit, interactive **"What-If" RAC Reward Calculator**, and a **100% on-chain `14/30/60/90`-SB Project History** chart + trend (`superblocks N true`).
  - **Superblock Analysis, Scraper Convergence, Beacons, Protocol Rules & CPID Leaderboard (`Z`):** Superblock health & overdue detection, configurable historical cadence (`14/30/60/90` SBs) with late-interval (>28h) flags, **Compare Any 2 Superblocks** diff, table ↔ chart + trend toggle, live `convergencereport` + `listmanifests` scraper addresses/timestamps/content hashes, sortable `currentcontractaverage` project averages, **Network CPID Leaderboard** (Top 50 researchers + your exact rank & percentile with one-click CPID inspect), searchable/filterable **Network Beacons Explorer** (`beaconreport`: All / Active / Pending / Expiring ≤30d), and **On-Chain Protocol Rules** (`listprotocolentries` with decoded rational fractions + opt-in bounded 7-day network MRC stats).
  - **Live Color Theme Previews (`s → Theme`):** Clickable Cairo theme preset cards (**`Gridcoin`** official purple default, `Xed Cobalt`, `Dracula`, `Nord`, `Gruvbox Dark`, `Matrix`, `Custom`) with a real-time mini-dashboard preview in GTK 4 and 24-bit ANSI truecolor preview strips in TUI.
  - Daemon Info inspector (version, uptime, sync, superblock, optional `getclockstats` Network Time Quorum, official GitHub release Leisure/MANDATORY check), interactive **RPC Console** (redacting sensitive commands), **`gridcoinresearch.conf` Editor & Live Addnode Health Checker (`F`)** (curated `[main]`/`[test]` options with descriptions, lossless comment/section preservation, atomic `0600` + `.bak` save locally or over SSH, concurrent DNS + TCP P2P + live peer addnode reachability probe, one-click dead-node pruning, Paste & Test list import, and live `addnode` RPC apply), Peer Management (`addnode` / `disconnectnode` / `setban`), Graceful Daemon Stop (`W`), and live filterable **`debug.log`** viewer.
- **Zero Third-Party `pip` Dependencies:** `core/` and `cli/` use Python 3.9+ standard library only; `gui/` uses system PyGObject GTK 4 only.

---

## Security Model (Variant B)

1. **Local Nodes (`127.0.0.1` / `localhost`):** Direct local loopback HTTP JSON-RPC (`http://127.0.0.1:15715` or custom port), auto-discovering local `.cookie` or `gridcoinresearch.conf`.
2. **Remote Nodes — Mandatory Encrypted OpenSSH Tunnel Only:**
   - Remote `gridcoinresearchd` stays strictly bound to `127.0.0.1` (`rpcallowip=127.0.0.1`). No RPC ports are ever opened on LAN or WAN.
   - `gridcoin_mon` opens an encrypted local port-forwarding tunnel (`ssh -N -L 127.0.0.1:<local>:127.0.0.1:<remote>`, optional `-J` ProxyJump/Bastion) and sends JSON-RPC strictly inside the tunnel.
   - Direct unencrypted HTTP JSON-RPC to non-loopback hosts is blocked by design.
3. **Wallet-Grade Secret Hygiene:**
   - Wallet passphrases and remote `.cookie` tokens are **never written to disk** (memory-only, cleared on exit/lock) and never passed via remote shell `argv`.
   - Config directory enforces `0700` and atomic `0600` writes on `config.json` (POSIX).
   - Secrets are redacted from crash logs, RPC console history, debug views, and UI tooltips.
   - Address validation is always delegated to `validateaddress` RPC (post-quantum ready).

---

## Installation

### Debian / Ubuntu / Linux Mint (APT Repository or `.deb`)

**Option A — Shared Signed APT Repository (automatic updates via `apt`):**

```bash
sudo mkdir -p /etc/apt/keyrings
curl -fsSL https://tarmoilves.github.io/apt-repo/public.gpg | sudo gpg --dearmor -o /etc/apt/keyrings/tarmoilves-apt.gpg
sudo tee /etc/apt/sources.list.d/tarmoilves.sources >/dev/null <<'EOF'
Types: deb
URIs: https://tarmoilves.github.io/apt-repo
Suites: stable
Components: main
Signed-By: /etc/apt/keyrings/tarmoilves-apt.gpg
EOF
sudo apt update && sudo apt install gridcoin-mon
```

*(To opt into `dev` pre-release test builds, set `Suites: dev` in `/etc/apt/sources.list.d/tarmoilves.sources`.)*

**Option B — Download `.deb` from GitHub Releases:**

```bash
sudo apt install ./gridcoin-mon_*_all.deb
```

### Windows x64 (Standalone Installer or Portable ZIP)

Download from [GitHub Releases](https://github.com/TarmoIlves/gridcoin_mon/releases):
- **`gridcoin_mon-setup-x64.exe`** — Standalone Inno Setup installer with bundled GTK 4, Cairo, Adwaita icons, and native Win32 system tray (no Python or GTK installation required).
- **`gridcoin_mon-portable-x64.zip`** — Extract anywhere; includes `portable.txt` so `config.json` stays next to `gridcoin-mon.exe`.

> **Note:** On first run, Windows Defender SmartScreen may show a warning for unsigned open-source binaries (*More info → Run anyway*). Remote SSH tunneling uses Windows' built-in OpenSSH client (`ssh.exe`).

### Linux from Source (`install.sh` or `pipx`)

Requires Python 3.9+ (and system PyGObject GTK 4 for the desktop GUI: `sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-4.0 openssh-client`):

```bash
git clone https://github.com/TarmoIlves/gridcoin_mon.git
cd gridcoin_mon
./install.sh
```

Or with `pipx`:

```bash
pipx install --system-site-packages .
```

---

## Quick Start & Offline `--demo` Mode

Try the full GTK 4 or Terminal TUI immediately with 100% synthetic data (zero network, SSH, or config changes):

```bash
gridcoin-mon --demo          # Auto-selects GTK 4 on desktop or TUI on TTY
gridcoin-gtk --demo          # GTK 4 desktop preview
gridcoin-watch --demo        # Terminal TUI + btop-style Braille charts preview
```

To connect to your live daemon(s), run `gridcoin-mon` and press **`Ctrl+,`** (GTK 4) or **`s`** (TUI) to add your local or SSH-tunneled Mainnet/Testnet nodes.

---

## Remote Server Setup (Encrypted SSH Tunnel)

On your headless Linux server running `gridcoinresearchd`:
1. Ensure `gridcoinresearch.conf` has `server=1` and keeps RPC loopback-only (`rpcallowip=127.0.0.1`, default mainnet port `15715`, testnet `25715`).
2. Verify SSH key authentication (`ssh-copy-id user@your-server`) works cleanly.
3. In **Gridcoin Monitor → Settings → Nodes**, add a node with the server's hostname/IP, RPC port, SSH user, optional SSH port/Jump host, and leave RPC user/password empty to auto-read the remote `.cookie` in memory over SSH.

---

## Keyboard Shortcuts

| Key | Action |
|---|---|
| `1` – `6` | Switch tabs: Blocks, Transactions, Peers, Research, Polls, **Fleet** |
| `←` / `→` | Switch previous / next configured node |
| `↑` / `↓` (`j` / `k`) | Move row selection (TUI) |
| `Enter` / `Space` / `v` | Inspect selected item (or open selected node on `6: Fleet`) |
| `G` / `h` (`#`) / `Z` | **Statistics & Charts** · **Block Lookup (Height/Hash/CPID)** · **Superblock Analysis & Δ Delta** |
| `m` / `n` / `c` | **Mempool & Pending MRC** · **Network Health & Consensus** · **Chain Feed & 24h Supply** *(dev)* |
| `U` / `R` / `S` / `C` | Unlock/Lock · Receive & QR · Send GRC · UTXO, Split, What-If & Address Map |
| `A` / `P` / `Y` / `B` / `K` | Address Book · Passphrase/Encrypt · Sign/Verify · Beacon · Backup |
| `M` / `D` / `V` / `N` / `e` | MRC Claim · Side-Stakes · Vote Poll · Create Poll · Export CSV/JSON |
| `i` / `>` / `F` / `W` | Daemon Info & Updates · RPC Console · **`gridcoinresearch.conf` & Addnodes** · Stop Daemon |
| `t` / `Ctrl+,` (`s`) / `?` / `q` | Cycle Theme · Settings · Help · Quit |

---

## Verification & Testing

```bash
chmod +x gridcoin_watch.py gridcoin_gtk.py core/ssh_askpass.py install.sh packaging/debian/build_deb.sh
python3 -W error -c 'import pathlib, py_compile; [py_compile.compile(str(f), doraise=True) for f in pathlib.Path(".").rglob("*.py")]'
python3 -W error -m unittest discover -s tests -v
./gridcoin_gtk.py --smoke-test
```

---

## License

MIT License — see [LICENSE](LICENSE).
