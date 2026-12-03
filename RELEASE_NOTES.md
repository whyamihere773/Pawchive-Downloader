### ☁️ MEGA.nz Overhaul & Direct Account Login

* **Sign in directly to your MEGA.nz account**: Log in via the built-in MEGA.nz Sign-In window (handling 2FA and MEGA's login verification automatically) under Settings → Accounts to use your account's transfer quota and test your connection live. Your password is never saved — only your encrypted session is kept in the vault.
* **Support for all MEGA link formats**: Downloads now handle `mega.nz`, `mega.co.nz`, and `mega.io` links, legacy folder links, embedded links, and links pointing to a specific file or subfolder inside a shared folder (downloading only what you linked instead of the entire folder).
* **More reliable downloads & clearer errors**: Downloads now use HTTPS media links, automatically retry temporary server hiccups, gracefully fall back on public links if your session expires, and clearly report when a transfer quota limit is hit.

---

### ✨ New Features & Fixes

* **Universal Rate Governor & Legacy Threading option**: The **Rate Guard & Anti-Ban Governor** now protects **all supported sites** (Pawchive, cum.st, CoomerFans, Patreon, Pixiv Fanbox, SubscribeStar, Bunkr, Erome, and other web hosts) with isolated per-site speed calibration and redesigned glowing sliders. The older **Concurrency & Threading Engine** is now an opt-in **Legacy Threading Engine** toggle (off by default — turning it on disables the Rate Governor if you prefer manual worker counts and fixed delays).
* **Download missing or incomplete posts after Watchlist Rebuild**: When Watchlist Rebuild finds incomplete/mismatched or completely missing posts for a creator, a new **Sync Missing & Partial** button appears on their card with a breakdown menu letting you download **Both**, **Only Incomplete / Mismatched**, or **Only Completely Missing** posts in one click.
* **Manual CoomerFans verification window**: When CoomerFans shows a human verification check (`HTTP 503`), click **Verify CoomerFans** (or **Verify** in the Browser top bar) to complete the challenge in the built-in browser window — your clearance is verified before closing and saved automatically so browsing, images, and downloads resume right away.
* **Faster Browser loading fixed**: The Online Browser no longer hangs on "Loading…" while scanning local download folders — creator cards now appear right away and local "On Disk" badges fill in silently in the background.
* **Browser Sync failing on short or non-English post titles fixed**: Fixed a crash when syncing a creator from the built-in Browser whose folders contain short titles (under 4 characters) or Japanese/non-English titles, and improved `[YYYY-MM-DD]` date-prefixed folder matching during disk sync.
* **Structure & Engine layout overlap fixed**: Fixed the filename pattern selector overlapping checkboxes in the Folder Organization & Naming card.

---

> I hope you enjoy using Pawchive Downloader! If you run into any issues, notice unexpected behavior, or have ideas for improvements, please don't hesitate to open a bug report. Your feedback helps me make the app better with every update.
