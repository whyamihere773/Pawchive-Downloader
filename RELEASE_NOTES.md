### 🛠️ Critical Fix: Pawchive Archives & Permanent Files

* **Missing `.zip` archives and files on Pawchive fixed**: In v1.4.6, permanent files (such as `.zip`, `.7z`, `.rar`, `.apk`, and `.exe` attachments) on Patreon, Fanbox, and SubscribeStar creators hosted on Pawchive were silently skipped while only temporary images downloaded. Re-running a creator will now automatically skip already-downloaded images and grab all missing archives and files.
* **Mixed temporary + permanent Pawchive posts fixed**: Posts that contain both limited-time temporary files and permanent archives no longer wrongly skip the permanent `.7z`/`.zip` files as "Not Imported".
* **Pawchive download pacing fixed**: Downloads from Pawchive for Patreon, Fanbox, and SubscribeStar creators are no longer slowed down by double rate-limiting.

---

### 🗂️ New: Watchlist Disk-to-Posts Rebuild

* **Rebuild button on every Watchlist creator**: Click **Rebuild** on any tracked creator to scan their folder on disk, match every local file and subfolder against their online posts, and update your download archive and on-disk progress indicators.
* **Rebuild All button in Watchlist header**: Click **Rebuild All** (or **Rebuild Filtered**) at the top of the Watchlist tab to scan and match all your tracked creators with folders on disk in one click, with live progress and a click-to-stop toggle.

---

### 🎨 Browser On-Disk Color Coding Fixed

* **Green & yellow on-disk highlights restored on Pawchive**: Creator cards now light up green immediately on startup without having to open Local Mode first, and freshly downloaded or rebuilt creators update their on-disk outlines right away.
* **Better matching for date-prefixed & long folders**: Posts saved inside `[YYYY-MM-DD]` folders or truncated long titles now match accurately even when `post_info.txt` metadata files are turned off, so complete (green), partial (yellow), and missing posts show accurately.

---

> I hope you enjoy using Pawchive Downloader! If you run into any issues, notice unexpected behavior, or have ideas for improvements, please don't hesitate to open a bug report. Your feedback helps me make the app better with every update.
