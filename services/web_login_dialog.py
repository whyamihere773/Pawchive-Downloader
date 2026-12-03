"""
Lazy-Loaded Native In-App Sign-In Dialog (`QtWebEngine`).

Opens an isolated, off-the-record dark-themed login window for direct creator platforms
(`patreon`, `fanbox`, `subscribestar`, `subscribestar_adult`). Users sign in normally
(with full native support for 2FA, email verification codes, Cloudflare Turnstile, and
reCAPTCHA). The moment login succeeds, the dialog intercepts the session cookies and
matched `User-Agent`, validates them off the main thread, saves them to the DPAPI
encrypted `AuthManager` vault, and closes automatically.

Zero RAM overhead until opened; degrades cleanly when QtWebEngine is not bundled.
"""

from __future__ import annotations

import atexit
import re
import shutil
import tempfile
import threading
import uuid
from typing import Callable, Dict, List, Optional, Tuple

from core.logger import logger

WEB_LOGIN_SPECS: Dict[str, Dict[str, object]] = {
    "patreon": {
        "name": "Patreon",
        "login_url": "https://www.patreon.com/login",
        "capture_domains": ("patreon.com",),
        "required_cookies": ("session_id",),
        "success_hosts": ("patreon.com",),
        "non_login_paths": ("/home", "/c/", "/creators", "/settings", "/memberships"),
    },
    "fanbox": {
        "name": "Pixiv Fanbox",
        "login_url": "https://www.fanbox.cc/login",
        "capture_domains": ("fanbox.cc",),
        "required_cookies": ("FANBOXSESSID",),
        "success_hosts": ("fanbox.cc", "www.fanbox.cc"),
        "non_login_paths": ("/", "/manage", "/creators"),
    },
    "subscribestar": {
        "name": "SubscribeStar",
        "login_url": "https://www.subscribestar.com/login",
        "capture_domains": ("subscribestar.com",),
        "required_cookies": ("_subscribestar_session", "_personalization_id", "auth_token"),
        "success_hosts": ("subscribestar.com", "www.subscribestar.com"),
        "non_login_paths": ("/feed", "/subscriptions", "/profile", "/stars"),
    },
    "subscribestar_adult": {
        "name": "SubscribeStar Adult",
        "login_url": "https://subscribestar.adult/login",
        "capture_domains": ("subscribestar.adult",),
        "required_cookies": ("_subscribestar_session", "_personalization_id", "auth_token"),
        "success_hosts": ("subscribestar.adult", "www.subscribestar.adult"),
        "non_login_paths": ("/feed", "/subscriptions", "/profile", "/stars"),
    },
    "mega": {
        "name": "MEGA.nz",
        "login_url": "https://mega.nz/login",
        "capture_domains": ("mega.nz", "mega.io"),
        "required_cookies": (),
        "success_hosts": ("mega.nz", "www.mega.nz", "mega.io"),
        "non_login_paths": ("/fm", "/folder", "/file"),
        "storage_token_provider": True,
    },
    "coomerfans": {
        "name": "CoomerFans",
        "login_url": "https://coomerfans.com/",
        "capture_domains": ("coomerfans.com",),
        "required_cookies": ("bg_clearance", "cf_clearance"),
        "success_hosts": ("coomerfans.com", "www.coomerfans.com"),
        "non_login_paths": ("/", "/u/", "/p/", "/favorited"),
        "verification_only": True,
    },
}


def sanitize_webengine_ua(raw_ua: str) -> str:
    """Strip embedded QtWebEngine token so OAuth providers (Pixiv/Google) treat it as standard Chrome."""
    ua = (raw_ua or "").strip()
    if not ua:
        return (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36"
        )
    cleaned = re.sub(r"\s*QtWebEngine/\S+", "", ua).strip()
    return re.sub(r"\s{2,}", " ", cleaned)


def is_web_login_available() -> bool:
    """Return True if PySide6 QtWebEngineWidgets is importable in this runtime."""
    try:
        import PySide6.QtWebEngineWidgets  # noqa: F401
        import PySide6.QtWebEngineCore  # noqa: F401
        return True
    except Exception:
        return False


def open_provider_web_login(
    provider_id: str,
    on_finished: Callable[[str, bool, str], None],
    parent=None,
) -> bool:
    """
    Launch the native in-app sign-in window on the Qt GUI thread.
    `on_finished(provider_id, ok, message)` is always invoked on the GUI thread.
    Returns True if the dialog opened, False if WebEngine is unavailable or unsupported.
    """
    pid = (provider_id or "").strip().lower()
    spec = WEB_LOGIN_SPECS.get(pid)
    if not spec:
        on_finished(pid, False, f"In-app sign-in is not configured for '{pid}'.")
        return False

    if not is_web_login_available():
        on_finished(
            pid,
            False,
            f"In-app login component isn't available in this build. Use 1-Click Browser Import or Paste Cookie for {spec['name']}.",
        )
        return False

    try:
        from PySide6.QtCore import Qt, QTimer, QUrl, Signal
        from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout
        from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
        from PySide6.QtWebEngineWidgets import QWebEngineView
    except Exception as e:
        logger.warning(f"[WebLogin] Could not initialize QtWebEngineWidgets: {e}", category="auth")
        on_finished(pid, False, "Could not open in-app login window. Please use 1-Click Browser Import or Paste Cookie.")
        return False

    class _AuthWebPage(QWebEnginePage):
        """Supports OAuth popups (Pixiv/Google/Apple/X) sharing the same ephemeral login profile."""

        def __init__(self, profile, owner_dialog):
            super().__init__(profile, owner_dialog)
            self._owner = owner_dialog

        def createWindow(self, win_type):
            return self._owner._open_oauth_popup()

    class _ProviderWebLoginDialog(QDialog):
        _validationDone = Signal(bool, str, str, str)

        def __init__(self, dlg_parent=None):
            super().__init__(dlg_parent)
            self._pid = pid
            self._spec = spec
            self._cookies: Dict[str, str] = {}
            self._validating = False
            self._needs_recheck = False
            self._pixiv_rebound_done = False
            self._completed = False
            self._captured_ua = ""
            self._popups: List[QDialog] = []
            self._temp_profile_dir = tempfile.mkdtemp(prefix=f"pawchive_login_{pid}_")
            atexit.register(lambda d=self._temp_profile_dir: shutil.rmtree(d, ignore_errors=True))

            is_verify_only = bool(spec.get("verification_only"))
            self.setWindowTitle(
                f"Verify — {spec['name']}  |  Pawchive Downloader"
                if is_verify_only
                else f"Sign In — {spec['name']}  |  Pawchive Downloader"
            )
            self.resize(540, 720)
            self.setModal(False)
            self.setAttribute(Qt.WA_DeleteOnClose, True)
            self.setStyleSheet(
                "QDialog { background-color: #0B0E14; color: #F8FAFC; }"
                "QLabel { color: #CBD5E1; font-family: 'Segoe UI'; font-size: 12px; }"
                "QPushButton { background-color: #161E2E; color: #E2E8F0; border: 1px solid #334155;"
                " border-radius: 6px; padding: 5px 12px; font-weight: 600; }"
                "QPushButton:hover { background-color: #1E293B; border-color: #38BDF8; }"
            )

            root = QVBoxLayout(self)
            root.setContentsMargins(10, 10, 10, 10)
            root.setSpacing(8)

            hdr = QHBoxLayout()
            self._status_lbl = QLabel(
                f"Complete the {spec['name']} verification check below. Once the site loads, your clearance will be saved automatically."
                if is_verify_only
                else f"Sign in to your {spec['name']} account below. Your session will be saved automatically to the encrypted vault."
            )
            self._status_lbl.setWordWrap(True)
            hdr.addWidget(self._status_lbl, 1)

            self._verify_btn = QPushButton("Check Verification" if is_verify_only else "Check Login")
            self._verify_btn.clicked.connect(self._on_manual_check_clicked)
            hdr.addWidget(self._verify_btn)

            cancel_btn = QPushButton("Cancel")
            cancel_btn.clicked.connect(self.reject)
            hdr.addWidget(cancel_btn)
            root.addLayout(hdr)

            # Secondary strip: System Browser + 1-Click Import (hidden for localStorage-token or verification-only providers)
            if not spec.get("storage_token_provider") and not is_verify_only:
                ext_row = QHBoxLayout()
                ext_lbl = QLabel("Google / Apple login or verification issue? Sign in with your browser, then import:")
                ext_lbl.setStyleSheet("color: #94A3B8; font-size: 11px;")
                ext_lbl.setWordWrap(True)
                ext_row.addWidget(ext_lbl, 1)

                open_ext_btn = QPushButton("Open in My Browser ↗")
                open_ext_btn.clicked.connect(self._open_in_system_browser)
                ext_row.addWidget(open_ext_btn)

                imp_btn = QPushButton("Import from Browser")
                imp_btn.clicked.connect(self._import_from_system_browser)
                ext_row.addWidget(imp_btn)
                root.addLayout(ext_row)

            # Ephemeral named profile backed by a temporary directory wiped on close:
            # Unlike an off-the-record Incognito profile, this allows cross-site SSO redirects
            # (e.g. accounts.pixiv.net -> www.fanbox.cc -> api.fanbox.cc) and Storage Access API
            # while leaving zero data on disk once the dialog closes.
            profile_name = f"pawchive_login_{pid}_{uuid.uuid4().hex[:8]}"
            self._profile = QWebEngineProfile(profile_name, self)
            self._profile.setPersistentStoragePath(self._temp_profile_dir)
            self._profile.setCachePath(self._temp_profile_dir)
            self._profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.AllowPersistentCookies)
            clean_ua = sanitize_webengine_ua(str(self._profile.httpUserAgent() or ""))
            self._profile.setHttpUserAgent(clean_ua)
            self._profile.setHttpAcceptLanguage("en-US,en;q=0.9")
            self._captured_ua = clean_ua

            settings = self._profile.settings()
            settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
            settings.setAttribute(QWebEngineSettings.WebAttribute.LocalStorageEnabled, True)
            settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows, True)
            settings.setAttribute(QWebEngineSettings.WebAttribute.AllowWindowActivationFromJavaScript, True)

            self._cookie_store = self._profile.cookieStore()
            self._cookie_store.cookieAdded.connect(self._on_cookie_added)
            self._cookie_store.cookieRemoved.connect(self._on_cookie_removed)

            self._page = _AuthWebPage(self._profile, self)
            self._view = QWebEngineView(self)
            self._view.setPage(self._page)
            self._view.urlChanged.connect(self._on_url_changed)
            self._view.loadFinished.connect(self._on_load_finished)
            root.addWidget(self._view, 1)

            self._debounce_timer = QTimer(self)
            self._debounce_timer.setSingleShot(True)
            self._debounce_timer.setInterval(1200)
            self._debounce_timer.timeout.connect(lambda: self._trigger_validation(manual=False))

            self._storage_poll_timer = QTimer(self)
            self._storage_poll_timer.setInterval(1500)
            self._storage_poll_timer.timeout.connect(lambda: self._poll_storage_token(manual=False))
            self._last_checked_token = ""
            self._pending_extra_details: Dict[str, str] = {}
            if spec.get("storage_token_provider"):
                self._storage_poll_timer.start()

            self._validationDone.connect(self._on_validation_done)
            self._view.load(QUrl(str(spec["login_url"])))
            logger.info(f"[WebLogin] Opened in-app sign-in window for {spec['name']}", category="auth")

        def _open_oauth_popup(self):
            popup = QDialog(self)
            popup.setWindowTitle(f"Sign In — {self._spec['name']}")
            popup.resize(500, 660)
            popup.setAttribute(Qt.WA_DeleteOnClose, True)
            lay = QVBoxLayout(popup)
            lay.setContentsMargins(0, 0, 0, 0)
            p_page = _AuthWebPage(self._profile, popup)
            p_view = QWebEngineView(popup)
            p_view.setPage(p_page)
            p_page.windowCloseRequested.connect(popup.close)
            lay.addWidget(p_view)

            def _on_popup_closed(*_args):
                if popup in self._popups:
                    self._popups.remove(popup)
                try:
                    p_view.setPage(None)
                    p_page.setParent(None)
                    p_page.deleteLater()
                except Exception:
                    pass

            popup.finished.connect(_on_popup_closed)
            self._popups.append(popup)
            popup.show()
            popup.raise_()
            return p_page

        def _domain_matches(self, raw_domain: str) -> bool:
            dom = (raw_domain or "").strip().lower().lstrip(".")
            for target in self._spec["capture_domains"]:
                t = str(target).lower().lstrip(".")
                if dom == t or dom.endswith("." + t):
                    return True
            return False

        def _on_cookie_added(self, cookie) -> None:
            if self._completed:
                return
            try:
                dom = str(cookie.domain() or "")
                if not self._domain_matches(dom):
                    return
                name = bytes(cookie.name()).decode("utf-8", errors="ignore").strip()
                val = bytes(cookie.value()).decode("utf-8", errors="ignore").strip()
                if not name or not val:
                    return
                self._cookies[name] = val
                if name in self._spec["required_cookies"]:
                    if self._validating:
                        self._needs_recheck = True
                    else:
                        self._debounce_timer.start()
            except Exception:
                pass

        def _open_in_system_browser(self) -> None:
            try:
                from PySide6.QtGui import QDesktopServices
                QDesktopServices.openUrl(QUrl(str(self._spec["login_url"])))
                self._status_lbl.setText(
                    f"Opened {self._spec['name']} in your browser. After signing in there, click 'Import from Browser'."
                )
            except Exception as e:
                self._status_lbl.setText(f"Could not open system browser: {e}")

        def _import_from_system_browser(self) -> None:
            if self._completed or self._validating:
                return
            self._validating = True
            self._status_lbl.setText(f"Importing {self._spec['name']} session from your browser…")
            ua = self._captured_ua

            def _imp_worker():
                if self._completed:
                    return
                try:
                    from services.cookie_importer import browser_cookie_importer
                    from services.direct_providers import direct_provider_registry

                    res = browser_cookie_importer.import_for_provider(self._pid)
                    cookie_str = str((res or {}).get("cookie_string") or "").strip()
                    if not cookie_str:
                        self._safe_emit_validation(False, "No browser cookies found.", "", "")
                        return
                    prov = direct_provider_registry.get(self._pid)
                    if prov is not None:
                        ok, msg, details = prov.validate_session(cookie=cookie_str, user_agent=ua)
                        uname = str((details or {}).get("username") or "")
                        self._safe_emit_validation(bool(ok), str(msg or ""), cookie_str, uname)
                        return
                    self._safe_emit_validation(True, f"Imported {self._spec['name']} cookies.", cookie_str, "")
                except Exception as e:
                    self._safe_emit_validation(False, str(e), "", "")

            threading.Thread(target=_imp_worker, daemon=True, name=f"WebLoginImport_{self._pid}").start()

        def _on_cookie_removed(self, cookie) -> None:
            if self._completed:
                return
            try:
                dom = str(cookie.domain() or "")
                if not self._domain_matches(dom):
                    return
                name = bytes(cookie.name()).decode("utf-8", errors="ignore").strip()
                val = bytes(cookie.value()).decode("utf-8", errors="ignore").strip()
                # Only remove if the evicted value still matches — never wipe a freshly rotated session cookie!
                if name and (not val or self._cookies.get(name) == val):
                    self._cookies.pop(name, None)
            except Exception:
                pass

        def _on_manual_check_clicked(self) -> None:
            if self._completed:
                return
            if self._spec.get("storage_token_provider"):
                self._poll_storage_token(manual=True)
                return
            try:
                self._cookie_store.loadAllCookies()
            except Exception:
                pass
            QTimer.singleShot(200, lambda: self._trigger_validation(manual=True))

        def _poll_storage_token(self, manual: bool = False) -> None:
            if self._completed or self._validating or not self._spec.get("storage_token_provider"):
                return
            host = (self._view.url().host() or "").lower()
            if not any(host == h or host.endswith("." + h) for h in self._spec["success_hosts"]):
                if manual:
                    self._status_lbl.setText(f"Finish signing in on {self._spec['name']} first.")
                return
            js = (
                "(function(){"
                "try{"
                "  var ks=['sid','u_sid'];"
                "  for(var i=0;i<ks.length;i++){"
                "    var v=(window.localStorage&&localStorage.getItem(ks[i]))||"
                "          (window.sessionStorage&&sessionStorage.getItem(ks[i]))||'';"
                "    if(v&&typeof v==='string'){"
                "      v=v.replace(/^\"+|\"+$/g,'').trim();"
                "      if(v.length>=20) return v;"
                "    }"
                "  }"
                "  if(typeof window.u_sid==='string'&&window.u_sid.trim().length>=20) return window.u_sid.trim();"
                "}catch(e){}"
                "return '';"
                "})();"
            )
            try:
                self._page.runJavaScript(js, lambda res: self._on_storage_token_read(res, manual))
            except Exception:
                pass

        def _on_storage_token_read(self, raw_token, manual: bool) -> None:
            if self._completed or self._validating:
                return
            sid = str(raw_token or "").strip()
            if len(sid) < 20:
                if manual:
                    self._status_lbl.setText(f"Not signed in yet — finish logging in on {self._spec['name']} first.")
                return
            if not manual and sid == self._last_checked_token:
                return
            self._last_checked_token = sid
            self._validating = True
            self._status_lbl.setText(f"Verifying {self._spec['name']} session…")

            def _mega_worker():
                if self._completed:
                    return
                try:
                    from services.cloud_providers.mega_auth import validate_mega_session
                    ok, msg, details = validate_mega_session(sid)
                    if ok:
                        self._pending_extra_details = {
                            "account_type": str((details or {}).get("account_type") or ""),
                        }
                    uname = str((details or {}).get("username") or "")
                    self._safe_emit_validation(bool(ok), str(msg or ""), sid, uname)
                except Exception as e:
                    self._safe_emit_validation(False, str(e), sid, "")

            threading.Thread(target=_mega_worker, daemon=True, name=f"WebLoginVerify_{self._pid}").start()

        def _on_load_finished(self, ok: bool) -> None:
            if not ok or self._completed:
                return
            qurl = self._view.url()
            host = (qurl.host() or "").lower()
            path = (qurl.path() or "/").lower()
            if any(host == h or host.endswith("." + h) for h in self._spec["success_hosts"]):
                if "login" not in path and "signin" not in path:
                    try:
                        self._cookie_store.loadAllCookies()
                    except Exception:
                        pass
                    if self._validating:
                        self._needs_recheck = True
                    else:
                        self._debounce_timer.start()

        def _on_url_changed(self, qurl: QUrl) -> None:
            if self._completed:
                return
            host = (qurl.host() or "").lower()
            path = (qurl.path() or "/").lower()
            # If Pixiv 2FA/login dropped return_to and landed on pixiv.net home, bounce to Fanbox auth handoff
            if self._pid == "fanbox" and not self._pixiv_rebound_done:
                if host in ("www.pixiv.net", "pixiv.net") and "login" not in path:
                    if not any(k in self._cookies for k in self._spec["required_cookies"]):
                        self._pixiv_rebound_done = True
                        self._status_lbl.setText("Completing Pixiv → Fanbox sign-in handoff…")
                        self._view.load(QUrl("https://www.fanbox.cc/auth/start"))
                        return
            if any(host == h or host.endswith("." + h) for h in self._spec["success_hosts"]):
                if "login" not in path and "signin" not in path:
                    if any(k in self._cookies for k in self._spec["required_cookies"]):
                        if self._validating:
                            self._needs_recheck = True
                        else:
                            self._debounce_timer.start()

        def _build_cookie_header(self) -> str:
            return "; ".join(f"{k}={v}" for k, v in self._cookies.items() if k and v)

        def _safe_emit_validation(self, ok: bool, msg: str, cookie_str: str, username: str) -> None:
            if self._completed:
                return
            try:
                self._validationDone.emit(bool(ok), str(msg or ""), cookie_str, username)
            except RuntimeError:
                # Dialog was closed and deleted while background verification was still in flight
                pass

        def _trigger_validation(self, manual: bool = False) -> None:
            if self._completed or self._validating:
                return
            cookie_str = self._build_cookie_header()
            has_req = any(k in self._cookies for k in self._spec["required_cookies"])
            if not cookie_str or (not has_req and not manual):
                if manual:
                    self._status_lbl.setText(f"Not signed in yet — finish logging in on {self._spec['name']} first.")
                return
            self._validating = True
            self._status_lbl.setText(f"Verifying {self._spec['name']} session…")
            ua = self._captured_ua
            cookie_names = sorted(self._cookies.keys())
            logger.debug(f"[WebLogin] Validating {self._pid} session (cookie names: {cookie_names})", category="auth")

            def _worker():
                if self._completed:
                    return
                try:
                    if self._spec.get("verification_only") and self._pid == "coomerfans":
                        from services.coomerfans_client import CoomerFansClient, DEFAULT_HEADERS, _create_http_session
                        hdrs = {
                            **DEFAULT_HEADERS,
                            "User-Agent": ua or DEFAULT_HEADERS["User-Agent"],
                            "Cookie": cookie_str,
                        }
                        s_chk = _create_http_session()
                        # Check 2 pages so a single unchallenged hit without real clearance never false-positives
                        passed_all = True
                        for test_url in ("https://coomerfans.com/", "https://coomerfans.com/?page=2"):
                            resp = s_chk.get(test_url, headers=hdrs, timeout=12)
                            if resp.status_code != 200 or CoomerFansClient._is_challenge_response(resp):
                                passed_all = False
                                break
                            body = resp.text or ""
                            if "/u/" not in body and 'class="thumb"' not in body.lower() and "class='thumb'" not in body.lower():
                                passed_all = False
                                break
                        if passed_all:
                            self._safe_emit_validation(
                                True,
                                "CoomerFans verification complete! Clearance saved.",
                                cookie_str,
                                "",
                            )
                            return
                        self._safe_emit_validation(
                            False,
                            "Verification not completed yet — finish the check in the window below.",
                            cookie_str,
                            "",
                        )
                        return

                    from services.direct_providers import direct_provider_registry
                    prov = direct_provider_registry.get(self._pid)
                    if prov is not None:
                        ok, msg, details = prov.validate_session(cookie=cookie_str, user_agent=ua)
                        uname = str((details or {}).get("username") or "")
                        self._safe_emit_validation(bool(ok), str(msg or ""), cookie_str, uname)
                        return
                    self._safe_emit_validation(True, f"{self._spec['name']} session captured.", cookie_str, "")
                except Exception as e:
                    self._safe_emit_validation(False, str(e), cookie_str, "")

            threading.Thread(target=_worker, daemon=True, name=f"WebLoginVerify_{self._pid}").start()

        def _on_validation_done(self, ok: bool, msg: str, cookie_str: str, username: str) -> None:
            self._validating = False
            if self._completed:
                return
            if ok:
                self._completed = True
                try:
                    self._storage_poll_timer.stop()
                except Exception:
                    pass
                try:
                    import time
                    from core.auth_manager import auth_manager
                    from core.rate_governor_registry import rate_governor_registry
                    if self._spec.get("storage_token_provider"):
                        payload = {
                            "token": cookie_str,
                            "domain": "mega.nz",
                            "last_login": int(time.time()),
                            "last_verified": int(time.time()),
                        }
                        if self._pending_extra_details.get("account_type"):
                            payload["account_type"] = self._pending_extra_details["account_type"]
                    else:
                        payload = {
                            "cookie": cookie_str,
                            "user_agent": self._captured_ua,
                            "last_verified": int(time.time()),
                        }
                    if username:
                        payload["username"] = username
                    auth_manager.set_credential(self._pid, payload)
                    if self._spec.get("verification_only"):
                        from core.providers import set_runtime_cookies, set_runtime_user_agent
                        if self._cookies:
                            set_runtime_cookies(self._pid, dict(self._cookies))
                        if self._captured_ua:
                            set_runtime_user_agent(self._pid, self._captured_ua)
                    rate_governor_registry.clear_auth_expired(self._pid)
                except Exception as e:
                    logger.error(f"[WebLogin] Failed saving {self._pid} session: {e}", category="auth")
                self._status_lbl.setText(f"Signed in! {msg}")
                self.accept()
                on_finished(self._pid, True, msg or f"Connected to {self._spec['name']}.")
            else:
                if self._needs_recheck:
                    self._needs_recheck = False
                    self._debounce_timer.start()
                else:
                    self._status_lbl.setText(f"Waiting for sign-in ({msg or 'complete login below'})…")

        def _teardown_webengine(self) -> None:
            if getattr(self, "_webengine_torn_down", False):
                return
            self._webengine_torn_down = True
            for popup in list(self._popups):
                try:
                    popup.close()
                except Exception:
                    pass
            self._popups.clear()
            try:
                self._profile.cookieStore().deleteAllCookies()
            except Exception:
                pass
            try:
                if getattr(self, "_view", None) is not None:
                    self._view.setPage(None)
                if getattr(self, "_page", None) is not None:
                    self._page.setParent(None)
                    self._page.deleteLater()
                    self._page = None
            except Exception:
                pass

        def accept(self) -> None:
            try:
                self._debounce_timer.stop()
                self._storage_poll_timer.stop()
            except Exception:
                pass
            self._teardown_webengine()
            super().accept()

        def reject(self) -> None:
            try:
                self._debounce_timer.stop()
                self._storage_poll_timer.stop()
            except Exception:
                pass
            if not self._completed:
                self._completed = True
                on_finished(self._pid, False, "Sign-in cancelled.")
            self._teardown_webengine()
            super().reject()

        def closeEvent(self, event) -> None:
            try:
                self._debounce_timer.stop()
                self._storage_poll_timer.stop()
            except Exception:
                pass
            if not self._completed:
                self._completed = True
                on_finished(self._pid, False, "Sign-in window closed.")
            self._teardown_webengine()
            tmp_dir = getattr(self, "_temp_profile_dir", "")
            if tmp_dir:
                QTimer.singleShot(800, lambda d=tmp_dir: shutil.rmtree(d, ignore_errors=True))
            super().closeEvent(event)

    # Keep a reference on the active dialog until closed so Qt does not garbage-collect it
    dlg = _ProviderWebLoginDialog(parent)
    _ACTIVE_WEB_LOGIN_DIALOGS[pid] = dlg

    def _cleanup():
        _ACTIVE_WEB_LOGIN_DIALOGS.pop(pid, None)

    dlg.destroyed.connect(_cleanup)
    dlg.show()
    dlg.raise_()
    dlg.activateWindow()
    return True


_ACTIVE_WEB_LOGIN_DIALOGS: Dict[str, object] = {}
