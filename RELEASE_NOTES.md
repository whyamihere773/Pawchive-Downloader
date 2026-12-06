### 🗂️ Two-Option Watchlist Rebuild & Small-Window Polish

* **Rebuild Settings & Layout modal (offline + optional online sync)**: Clicking **Rebuild** on a Watchlist creator — or **Rebuild All** in the Watchlist header — now gives you two options. Picking **Rebuild Local Layout** opens a tabbed settings modal with a live output path preview covering folder layout (post subfolders, date folders, file-type grouping, Known/Unknown, tag folders, manga numbering, `[service]` folder tag, filename styles, and word removal), offline file processing (WebP compression, post-date timestamps, audio metadata tags, sidecars, and duplicate removal), and online filters — with a clear notice letting you choose whether to stay offline, download only missing/new files not on disk, or wipe and re-download the whole creator.
* **Check Missing & Match Disk**: The second Rebuild option runs the online disk-to-posts scan to update Archive and Browser on-disk indicators and surface any missing or incomplete posts ready to download.
* **Fixed Watchlist overflow on smaller windows**: The Watchlist header, action buttons, and creator cards now wrap and adapt cleanly at narrow window sizes so buttons and badges are never cut off.

---

### 📦 Archive & Post Title Fixes

* **Missing `.zip` / `.rar` attachments now detected and saved properly**: Fixed an issue where posts containing archive attachments whose display name omitted the file extension (for example, `SamplePack` instead of `SamplePack.zip`) were missed by **Archives Only** and exact extension filters, ignored by **Skip Archives**, or saved without their file extension.
* **Post titles with angle brackets `< >` no longer get cut off**: Fixed an issue where text inside angle brackets (such as `<Shark Protocol> 1-3p`) was mistakenly stripped out as HTML. Titles now display in full across the app and save cleanly using square brackets (`[Shark Protocol] 1-3p`) in folder and file names.

---

### 📁 Creator Folder Naming & Watchlist Fixes

* **No more folder collisions for creators with the same display name**: Creators who share a common display name now automatically include their unique `@handle` in their default download folder (for example, `Max (@max_creator_name) [onlyfans]`), so different creators no longer save into the same folder.
* **Watchlist "Default" folder button now sticks after saving**: Clicking **Default** and **Save Settings** in a creator's Watchlist settings now permanently switches to the default folder instead of reverting back to the old folder after saving, checking for updates, or restarting the app.
* **Smooth migration for existing downloads**: If files already exist in an older folder when resetting a creator to **Default**, the app now asks whether to move them to the new default folder or keep them where they are while sending new downloads to the default folder.

---

> I hope you enjoy using Pawchive Downloader! If you run into any issues, notice unexpected behavior, or have ideas for improvements, please don't hesitate to open a bug report. Your feedback helps me make the app better with every update.
