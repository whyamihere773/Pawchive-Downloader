### ✨ Direct Account Downloads (Patreon, Pixiv Fanbox & SubscribeStar)

* **Download directly from your own paid accounts**: Connect your **Patreon**, **Pixiv Fanbox**, **SubscribeStar**, and **SubscribeStar Adult** accounts to browse your subscriptions and followed creators and archive posts you have access to across Quick Download, Select Posts, and the built-in Browser.
* **Flexible sign-in & cookie import**: Sign in through the built-in login window (with a 1-click option to sign in via your regular browser for Google/Apple logins) or use 1-Click Browser Import and manual cookie paste in **Settings → Accounts**.
* **Clear tier & access indicators**: Browse any creator freely — free and unlocked posts download normally, while locked or higher-tier posts appear dimmed with a lock explanation showing what tier is required without interfering with your existing download-status colors.
* **Fast browsing & per-platform protection**: Upcoming pages and previews prefetch quietly in the background for near-instant page flips, each platform uses its own adaptive Rate Guard pacing to protect your account, and downloads share deduplication with your existing archive.

---

### 🔧 Pawchive Temporary Files & Full-Size Downloads

* **Expired temporary links now refresh automatically**: When a long or resumed Pawchive queue reaches temporary links that have expired, the app refreshes them before downloading instead of failing with HTTP 403 errors — even when index prefixes or custom filenames are enabled.
* **Resumed thumbnails upgrade to full-size automatically**: Queued or resumed Pawchive items that previously fell back to a small preview now check for a live full-size file and download the original instead of saving a thumbnail.
* **No more duplicate preview thumbnails**: Posts whose cover image and first attachment point to the same temporary file are now combined into a single full-size download instead of also saving a duplicate thumbnail.
* **Working temporary links are no longer skipped early**: Valid Pawchive temporary downloads are no longer wrongly treated as expired due to outdated expiration timestamps on the post.

---

### 🛠️ Fixes

* **Automatic recovery when video downloads drop**: Videos and large files that previously failed with "Connection dropped mid-download" (due to servers dropping connections before sending data) now automatically retry and resume on a fresh connection instead of stopping with an error.
* **CoomerFans browsing & downloads work again**: CoomerFans recently introduced a browser verification challenge that blocked downloads and prevented images from loading. Creator avatars, post previews, and downloads now all load normally.
* **Clearer error message for expired temporary links**: If a temporary Pawchive file is genuinely no longer available, the error now clearly explains that the temporary link expired instead of saying content is locked behind a membership tier.
* **Lighter refresh requests on multi-file posts**: Refreshing expired temporary links now looks up each post once and reuses the result across all files in that post.

---

### ⚙️ UI Improvements

* **File Naming & Subfolders in the main Downloader tab**: **Subfolder per post**, **Date Prefix**, **Index Prefix**, and the full **Filename Formatting Pattern** selector (including Custom Templates & live preview) are now directly accessible on the main **Downloader → Quick Download** tab as well as **Structure & Engine**, so getting post/video titles without subfolders is right in front of you.

---

> I hope you enjoy using Pawchive Downloader! If you run into any issues, notice unexpected behavior, or have ideas for improvements, please don't hesitate to open a bug report. Your feedback helps me make the app better with every update.
