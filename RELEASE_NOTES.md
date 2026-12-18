### ☁️ Cloud Downloads Overhaul

* **Whole folders, rebuilt exactly**: Cloud folder links are now downloaded file by file into the same folder and sub-folder structure as on the host, with interrupted files resuming where they stopped and files you already have skipped automatically.
* **Gofile downloads rebuilt from scratch**: Every sub-folder is downloaded, password-protected folders are unlocked with passwords found next to the link (or saved in your password bank), and guest, free and Premium accounts all work.
* **Google Drive without the 50-file limit**: Big folders download completely, and Google Docs, Sheets, Slides and Drawings are saved as Word, Excel, PowerPoint and image files.
* **Dropbox folders kept intact**: Shared Dropbox folders are downloaded file by file with their full structure instead of one giant ZIP (the ZIP is still used as a backup if needed).
* **Paste cloud links into the URL bar**: Gofile, Google Drive, Dropbox, OneDrive, MEGA, Pixeldrain and Proton Drive links can now be downloaded straight from the main URL bar. If something is already downloading, they wait in line and start as soon as it finishes.
* **Pick files before downloading**: Press Select Posts with a cloud link to see every file, folder by folder, and download only the ones you tick. The window opens straight away and fills in while the link is still being read. This works for all supported cloud hosts.
* **Preview cloud files**: Click an image, video or audio file in Select Posts to view it before downloading, including encrypted Proton Drive and MEGA files. Thumbnails appear where the host provides them (Gofile, Google Drive, Pixeldrain, Dropbox).
* **Password-protected links**: Locked links on Gofile, MEGA, Dropbox, OneDrive/SharePoint and Proton Drive now open. When none of your known passwords work, a window asks for it. Passwords are remembered for that link, and every password that has worked is tried automatically on other locked links, since creators often reuse one.

---

### 🆕 New Cloud Hosts

* **Pixeldrain**: Single files, lists and shared folders now download straight from the Link Vault and cloud download window, with each file checked for errors.
* **OneDrive & SharePoint**: Shared OneDrive files and folders (including work/school SharePoint "anyone with the link" shares) now download without an account.
* **Proton Drive**: Encrypted Proton Drive share links now download and are decrypted on your PC, including shares made with Proton's newest encryption. Big shares are read several folders at a time, so they open much faster. If the owner added an extra password, passwords found next to the link are tried automatically.
* **Better link detection**: OneDrive, SharePoint, Proton Drive and Pixeldrain folder links are now found in posts, shown with their own filters in the Link Vault, and included in link health checks.

---

### ⏳ Download Limits & Quotas

* **Links wait instead of failing**: When a host's free limit runs out (Pixeldrain's daily allowance, Google Drive's "too many downloads" quota, a Dropbox link that's temporarily disabled, or MEGA's transfer quota), the link joins a new **Waiting for quota** list and resumes by itself when the limit resets.
* **Survives restarts**: Waiting links are remembered after closing the app and continue into the same folders on the next launch; use **Try Now** or **Remove** from the list in the cloud download window.
* **Friendlier to every host**: Requests are spaced out and the app slows down together when a site asks it to, so your connection is far less likely to be blocked.

---

### 🔐 New Accounts

* **Gofile account sign-in**: Enter your email to get a login link, paste your account token, or use 1-Click Import. Premium accounts can optionally download whole folders as one ZIP (Settings → Accounts → Gofile).
* **Pixeldrain sign-in**: Log in with your username and password (two-factor codes supported), an e-mailed login link, or an API key; Premium accounts skip the free daily limits.
* **Google Drive sign-in (optional)**: Use 1-Click Import while signed in to Google in your browser to download files that were shared only with your account.

---

### 🛠️ Fixes

* **Unimported Pawchive posts no longer cause failed downloads**: Posts Pawchive hasn't imported yet are correctly marked as Not Imported again instead of being queued for full-size files that always failed.
* **Mouse wheel scrolling in Select Posts fixed** *(#60)*: The posts grid and a post's file list now scroll with the mouse wheel like every other list in the app, following your scroll settings. A different creator's posts now open at the top.
* **A stuck video can no longer freeze your downloads** *(#61)*: An embedded video (YouTube and others) that stops making progress, for example stuck at 99%, is now stopped after 5 minutes and marked as failed so you can retry it, instead of holding up every other download for hours.
* **Removing an artist stops their downloads** *(#61)*: Files of that artist that were still downloading are stopped right away, and the removed artist no longer reappears in the queue later with a leftover file.
* **Updater no longer crashes on some consoles**: Updating from a console window that can't show ✓ / ✗ symbols no longer stops halfway through.
* **Rate Guard remembers its latest state**: Fixed a case where an older speed profile could overwrite a newer one when the app saved it.

> I hope you enjoy using Pawchive Downloader! If you run into any issues, notice unexpected behavior, or have ideas for improvements, please don't hesitate to open a bug report. Your feedback helps me make the app better with every update.
