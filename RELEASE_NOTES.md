### ♿ New Accessibility Settings Tab

* **Dedicated Accessibility section**: All display, reading, motion, and workspace customization options now live together under **Settings → Accessibility** (including Language, Display Zoom, and Tab Visibility).
* **Full animations by default**: Every visual effect and smooth scroll curve remains enabled out of the box — you only turn them down or off if you prefer a calmer interface, and a one-click **Reset Accessibility Defaults** button restores everything anytime.

---

### 🖱️ Scrolling & Motion Controls

* **Disable smooth scrolling**: Turn off wheel momentum and acceleration for crisp, fixed-step scrolling that makes long lists and pages much easier to read while scrolling.
* **Custom scroll speed**: Fine-tune mouse wheel scroll speed from 0.5× to 2.0× with quick presets and step buttons.
* **Reduced Motion & Disable All Animations**: Choose **Reduced Motion** to soften bounces and slide effects, or toggle **Disable All Animations Completely** to eliminate every transition, tab switch slide, hover pop, spinner, and animated scroll across the entire app.
* **Disable media autoplay**: Stop animated GIFs, WebPs, and videos from autoplaying in galleries and previews until you click to play them.

---

### 👁️ Visual Readability & Color Support

* **Live UI & console text sizing**: Scale interface text (90%–140%) and Progress Log font size (9–18 px) immediately without restarting, plus an optional compact log prefix mode for less clutter.
* **High-Contrast Mode & Color-Blind Palettes**: Boost borders and text legibility, and pick from Deuteranopia, Protanopia, or Tritanopia palettes paired with clear status symbols so nothing relies on color alone.
* **Always-Visible Scrollbars**: Keep scrollbars permanently visible and wider across lists, galleries, and panels instead of fading out when idle.

---

### ⌨️ Input, Focus & Feedback

* **Strong Keyboard Focus & Tooltip Controls**: Highlight focused buttons and controls with bold outlines, adjust hover tooltip delay (or hide tooltips altogether), and optionally disable automatic select-all when clicking text fields.
* **Safety, Sound & Privacy Shield**: Guard destructive clear/delete actions with confirmations, mute all app sounds globally while keeping visual completion banners, and optionally snap Privacy Shield on/off instantly without blur transitions.

---

### 🛠️ CoomerFans Fixes

* **All photos and videos in CoomerFans posts now appear and download**: Fixed an issue where posts containing multiple videos or photos after a video were cut off after the first video in both the in-app Browser and the Downloader.
* **Complete previews in Select Posts**: Selecting posts from a CoomerFans creator now resolves every photo and video in each post instead of only showing the single preview thumbnail.
* **More reliable CoomerFans scanning**: Improved multi-post resolution with gentler pacing and automatic retries so posts are no longer silently skipped or truncated under load.

---

### 📁 Custom Folders & Sort-by-Year Fixes

* **Use your exact custom folder without forced `Artist [site]` nesting**: Setting a creator's download folder in Watchlist Settings now includes a **Use this exact folder** option, and pre-existing folders that already contain year-sorted archives (`2020`, `2021`, …) are automatically recognized instead of creating a duplicate `Artist [site]` subfolder inside them.
* **New "Creator Subfolder" toggle in Downloader**: Turn off **Creator Subfolder** under **Downloader → Folder Organization & Naming** to save posts (and year/month folders) straight into your chosen folder without wrapping them in an extra creator folder.
* **Consistent Sort by Year across every download mode**: Fixed cases where Browser sync, stale Watchlist snapshots, Select Posts, and cloud link downloads silently fell back to flat folders or ignored a creator's custom folder.

---

### 🎭 Watchlist Profiles, Fallback Sources & Library Adoption

* **Display-name changes no longer split creator folders**: Creators with a `@handle` now automatically reuse their existing folder even if they rename their display name later.
* **Multiple fallback sources per creator**: Attach backup creator URLs (such as pairing `cum.st` with `coomerfans.com`) inside a creator's Watchlist settings so Rebuild & Gap Sync automatically fill in missing periods and unavailable files while keeping your main source authoritative.
* **Adopt pre-existing downloads into your library**: Use **Adopt Existing Downloads** from a creator's Watchlist Rebuild menu or Settings to scan files downloaded before Pawchive (matching UUIDs, `*source.mp4` variants, filenames, and post IDs), preview matches safely, standardize them into your library layout, and skip re-downloading them.
* **Creator social links, custom portraits & Actors Directory**: Add social links (X/Twitter, Instagram, TikTok, etc.), custom photos, and actor/performer tags to Watchlist creators, then toggle the new **Actors** bar to browse actors with portraits and filter all creators featuring a specific actor in one click.

> I hope you enjoy using Pawchive Downloader! If you run into any issues, notice unexpected behavior, or have ideas for improvements, please don't hesitate to open a bug report. Your feedback helps me make the app better with every update.
