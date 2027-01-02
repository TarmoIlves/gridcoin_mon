"""Shared Help & Shortcuts reference text for GTK 4 and Terminal TUI."""

SHORTCUT_SECTIONS = [
    ("Navigation & Views", [
        ("1 / 2 / 3 / 4 / 5 / 6", "Switch tabs: Blocks, Transactions, Peers, Research, Polls, Fleet"),
        ("o / O (on Fleet tab)", "Cycle Fleet sort column / reverse sort order"),
        ("← / →  (or Ctrl+← / Ctrl+→)", "Switch previous / next configured Gridcoin node"),
        ("↑ / ↓  (j / k in TUI)", "Move row selection in active table"),
        ("Enter / Space / v", "Inspect selected item — or Open selected node on Fleet tab"),
        ("e (on Transactions tab)", "Export transactions & Today/7d/30d earnings to CSV or JSON"),
        ("a / x / X / b (Peers tab)", "Add peer / Disconnect / Ban / Manage Banned peers"),
        ("M / D (Research / global)", "Manual Reward Claim (MRC) / Inspect Side-Staking splits"),
        ("V (on Polls tab)", "Cast vote on selected active poll (votebyid)"),
        ("N (Polls / global)", "Create a new Gridcoin network poll (addpoll)"),
        ("f (on Polls tab)", "Toggle Active Only / Include Finished polls"),
        ("F5 / r", "Force immediate refresh"),
    ]),
    ("Wallet Controls", [
        ("U / Menu → Unlock / Lock", "Unlock (Staking Only or Full) or Lock encrypted wallet"),
        ("R / Menu → Receive & QR", "View receive addresses, show QR code, copy, or generate new"),
        ("S / Menu → Send GRC", "Validate recipient (or pick Address Book) & send with confirmation"),
        ("C / Menu → UTXO & Coin Control", "UTXO health, Split/Consolidate, Staking What-If, Address Balance Map & Coin Control"),
        ("A / Menu → Address Book", "Manage labeled contacts (used in Send & Transactions)"),
        ("P / Menu → Passphrase / Encrypt", "Change wallet passphrase or encrypt an unencrypted wallet"),
        ("Y / Menu → Sign / Verify", "Sign a message with your address or verify a signature"),
        ("B / Menu → Beacon", "Inspect beacon status & advertise / renew beacon"),
        ("K / Menu → Backup Wallet", "Trigger server-side backupwallet (wallet.dat & config)"),
    ]),
    ("Tools & Diagnostics", [
        ("G / Menu → Statistics & Charts", "On-chain Earnings (PoS/Research), Staking Freq, UTXOs, Chain Trends & Projects/Net"),
        ("h / # / Menu → Block Lookup", "Universal Explorer: Block height/hash, TxID, 32-char CPID, Date (YYYY-MM-DD) & Decoded TXs"),
        ("Z / Menu → Superblock Analysis", "Superblock health, cadence, Δ Daily Delta, scraper convergence & manifest hashes"),
        ("m / Menu → Mempool & Pending MRC", "Inspect live unconfirmed transactions, pending MRC claims, beacons & votes"),
        ("n / Menu → Network Health & Consensus", "Client adoption (versionreport), Block v15/v16 signaling, Peer Consensus & Orphans"),
        ("c / Menu → Chain Activity & Supply", "Live on-chain contract feed (MRC, Beacons, Polls/Votes) & 24h PoS/Research emission"),
        ("> / Menu → RPC Console", "Interactive JSON-RPC console with redacted secret history"),
        ("i / Menu → Daemon Info", "Backend gridcoinresearchd version, clock quorum, sync & update check"),
        ("F / Menu → Edit gridcoinresearch.conf", "Edit daemon config ([main]/[test]) & test/prune live vs dead addnodes"),
        ("W / Menu → Stop Daemon", "Gracefully stop gridcoinresearchd (requires STOP confirmation)"),
    ]),
    ("debug.log Panel", [
        ("l (TUI) / Filter dropdown", "Cycle severity filter (All / Warn+Err / Errors Only)"),
        ("/ (TUI) / Search box", "Filter debug.log lines by keyword"),
        ("Copy / Save", "Copy visible debug.log lines or export to a text file"),
    ]),
    ("Appearance & Settings", [
        ("t", "Cycle color theme preset live (Gridcoin, Xed Cobalt, Dracula, Nord, Gruvbox, Matrix)"),
        ("Ctrl+, / s", "Open Settings & Node / SSH Tunnel / Testnet configuration"),
        ("? / F1", "Open Help & Shortcuts"),
        ("q / Ctrl+Q", "Quit (cleanly closes all SSH tunnels and ControlMaster sockets)"),
    ]),
    ("Security Model (Variant B)", [
        ("Localhost (127.0.0.1)", "Direct local HTTP JSON-RPC reading ~/.GridcoinResearch/.cookie"),
        ("Remote Servers", "Mandatory encrypted OpenSSH tunnel (127.0.0.1:<local> -> 127.0.0.1:<rpc>)"),
        ("Zero Disk Secrets", "Remote .cookie tokens & SSH passphrases stay in memory only"),
    ]),
]


def format_help_plain():
    lines = []
    for title, items in SHORTCUT_SECTIONS:
        lines.append(title.upper())
        for key, desc in items:
            lines.append(f"  {key:<28} {desc}")
        lines.append("")
    return "\n".join(lines).rstrip()
