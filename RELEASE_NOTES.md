> [!CAUTION]
> <span style="color: #EF4444;">**Updater Notice:** The built-in updater was modified in this release and might not update automatically from older versions. If your in-app update fails or cannot connect, please download **v1.5.2** manually once from the release files below — future updates will work normally afterward.</span>

---

### 🔄 Updater Overhaul & Fixes

* **SOCKS5 proxies & VPN connections now work in packaged builds**: Packaged Windows and Linux builds now include full SOCKS5 proxy support and built-in security certificates so update checks and downloads connect reliably behind VPNs and local proxies.
* **Automatic recovery from leftover VPN or system proxies**: If Windows or Git still points to an old proxy that is turned off, the updater now automatically falls back to a direct connection instead of failing, and adds a one-click **Direct** button to bypass system proxies anytime.
* **Updater proxy stays separate from your downloads**: Setting a proxy inside the update window now applies only to app updates and no longer affects your normal creator or video downloads.
* **Interrupted update downloads now resume where they left off**: If your connection drops partway through downloading a new version, retrying continues from the already-downloaded progress instead of starting over from zero.
* **Clear error state when GitHub cannot be reached**: Fixed a bug where both the in-app update dialog and the standalone updater could mistakenly show a green "Up to date" message when the update check failed.
* **Future-proof two-stage self-updating installer**: Updates now unpack into a temporary folder and hand installation over to the incoming version's own updater, preventing file-in-use issues, keeping future updates compatible even across major layout changes.
* **Smoother source-code updates**: Fixed source installs getting blocked on future updates after using the archive download fallback.

---

> I hope you enjoy using Pawchive Downloader! If you run into any issues, notice unexpected behavior, or have ideas for improvements, please don't hesitate to open a bug report. Your feedback helps me make the app better with every update.
