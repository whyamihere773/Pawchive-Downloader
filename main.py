import sys
import os
import signal

os.environ["QT_QUICK_CONTROLS_STYLE"] = "Basic"
# Use default hardware-accelerated threaded render loop (Direct3D 11 on Windows) for silky smooth 60-144+ FPS

if sys.platform.startswith("linux"):
    # Respect user/desktop QT_QPA_PLATFORMTHEME if already set (avoids redundant host portal registration)
    os.environ.setdefault("QT_QPA_PLATFORMTHEME", "xdgdesktopportal")

from core.graphics_backend import parse_software_render_args, configure_qt_graphics_backend

_FORCE_SOFTWARE_RENDER, _CLEAN_ARGV = parse_software_render_args(sys.argv)
if _FORCE_SOFTWARE_RENDER:
    os.environ["QT_QUICK_BACKEND"] = "software"

if sys.platform == "win32":
    # Ensure Windows searches PySide6's directory for multimedia backend & FFmpeg DLLs
    try:
        import PySide6
        _pyside_dir = os.path.dirname(PySide6.__file__)
        if hasattr(os, "add_dll_directory") and os.path.isdir(_pyside_dir):
            os.add_dll_directory(_pyside_dir)
    except Exception:
        pass

# UI scale factor: applied before QApplication initializes so Qt renders properly scaled on 4K/HiDPI screens
try:
    from core.path_utils import get_config_dir
    import json
    _settings_path = os.path.join(get_config_dir(), "settings.json")
    if os.path.exists(_settings_path):
        with open(_settings_path, "r", encoding="utf-8") as _f:
            _raw_scale = json.load(_f).get("ui_scale")
        if _raw_scale is not None:
            _scale_val = float(_raw_scale)
            if _scale_val > 10.0:
                _scale_val = _scale_val / 100.0
            if 0.5 <= _scale_val <= 3.5:
                if abs(_scale_val - 1.0) < 0.01:
                    os.environ.pop("QT_SCALE_FACTOR", None)
                else:
                    os.environ["QT_SCALE_FACTOR"] = f"{_scale_val:.2f}".rstrip("0").rstrip(".")
except Exception:
    pass

from core.logger import logger

# Open this session's log file first, so everything after this (including errors while the app
# loads) ends up in logs/v<version>/ next to the app.
logger.start_session()
logger.install_crash_handlers()

# Dedicate the GUI main thread to Performance Cores (P-Cores) & above-normal priority (AGENTS.md Rule 2)
try:
    from core.thread_affinity import prioritize_main_thread_pcore
    _affinity_res = prioritize_main_thread_pcore()
    logger.debug(f"[MainThreadAffinity] {_affinity_res.get('detail', '')}", category="system")
except Exception:
    pass

# Initialize QtWebEngine lazily if bundled (must run before QApplication creation for in-app sign-in)
try:
    from PySide6.QtWebEngineQuick import QtWebEngineQuick  # noqa: E402
    QtWebEngineQuick.initialize()
except Exception:
    pass

from PySide6.QtWidgets import QApplication  # noqa: E402
from PySide6.QtQml import QQmlApplicationEngine  # noqa: E402
from PySide6.QtCore import QUrl, QTimer, QtMsgType, qInstallMessageHandler  # noqa: E402
from PySide6.QtGui import QIcon  # noqa: E402
from PySide6 import QtMultimedia  # noqa: E402, F401

from bridge.app_bridge import AppBridge  # noqa: E402


def _install_qt_message_handler():
    """QML errors and Qt warnings go to the log file (release builds have no console)."""
    levels = {
        QtMsgType.QtDebugMsg: "DEBUG",
        QtMsgType.QtInfoMsg: "INFO",
        QtMsgType.QtWarningMsg: "WARNING",
        QtMsgType.QtCriticalMsg: "ERROR",
        QtMsgType.QtFatalMsg: "ERROR",
    }
    seen = {}

    def _handler(mode, context, message):
        # Ignore benign internal Qt/FFmpeg cancellation notifications (e.g. when clearing source or stopping playback)
        if "Immediate exit requested" in message:
            return
        # Ignore expected 404s when a remote creator has no custom avatar or banner uploaded (UI shows fallback badge)
        if "QQuickImage: Error transferring https://" in message and "status code 404" in message:
            return

        # The same warning can fire thousands of times (e.g. on every frame); keep the first 20
        count = seen.get(message, 0) + 1
        seen[message] = count
        if count > 20:
            return
        if count == 20:
            message += "  (repeated 20 times; further copies of this message are hidden)"
        where = ""
        if context is not None and context.file and context.file not in message:
            where = f"  [{context.file}:{context.line}]"
        logger.log(message + where, levels.get(mode, "WARNING"), "qt")

        # Belt-and-suspenders guard against fatal Qt Quick RHI/OpenGL startup abort (SIGABRT) on Linux:
        # if Qt still hits qFatal on the graphics backend, relaunch seamlessly with --software-render.
        if (
            mode == QtMsgType.QtFatalMsg
            and sys.platform.startswith("linux")
            and os.environ.get("QT_QUICK_BACKEND", "").strip().lower() != "software"
            and os.environ.get("PAWCHIVE_SW_REEXEC") != "1"
            and any(k in message for k in ("Failed to initialize graphics backend", "Failed to create RHI"))
        ):
            logger.warning(
                "Hardware graphics backend failed during startup; relaunching automatically with --software-render...",
                category="system",
            )
            logger.end_session("relaunching in software render mode")
            os.environ["PAWCHIVE_SW_REEXEC"] = "1"
            os.environ["QT_QUICK_BACKEND"] = "software"
            try:
                args = list(sys.argv)
                if "--software-render" not in args:
                    args.append("--software-render")
                if getattr(sys, "frozen", False):
                    os.execv(sys.executable, [sys.executable, *args[1:]])
                else:
                    os.execv(sys.executable, [sys.executable, *args])
            except Exception:
                pass

    qInstallMessageHandler(_handler)


def _setup_memory_management(app, win, app_bridge, memory_collector):
    """Plug the parts that hold memory into the collector, and run full cleanups only when free."""
    import time as _time
    from PySide6.QtGui import QWindow
    from bridge.thumbnail_provider import media_cache

    def _mb(n):
        return f"{n / (1024 * 1024):.0f} MB"

    # Pictures / animations kept in memory: each expires 5 minutes after it was last shown
    memory_collector.register_cleanup_hook(media_cache.expire)
    memory_collector.register_reporter("pictures in memory", lambda: "{} ({})".format(media_cache.usage()[0], _mb(media_cache.usage()[1])))

    # AI models: unloaded after 5 minutes without use
    km = getattr(app_bridge, "known_manager", None)

    def _unload_idle_ai():
        for engine in (getattr(km, "semantic_matcher", None), getattr(km, "contextual_reasoner", None)):
            if engine is not None and hasattr(engine, "unload_if_idle") and engine.unload_if_idle():
                logger.debug(f"{type(engine).__name__}: unloaded after 5 minutes unused.", category="memory")

    def _ai_report():
        loaded = [name for name, engine in (("semantic matcher", getattr(km, "semantic_matcher", None)),
                                            ("language model", getattr(km, "contextual_reasoner", None)))
                  if engine is not None and getattr(engine, "is_loaded", lambda: False)()]
        return ", ".join(loaded) if loaded else "none loaded"

    memory_collector.register_cleanup_hook(_unload_idle_ai)
    memory_collector.register_reporter("AI models", _ai_report)
    memory_collector.register_reporter("download queue", lambda: f"{len(getattr(app_bridge.downloader, 'tasks', []) or [])} file(s)")

    # A full cleanup while the window is minimized, where a short pause can't be noticed
    last = {"t": 0.0}

    def _on_visibility(visibility):
        if visibility == QWindow.Visibility.Minimized and _time.monotonic() - last["t"] > 300:
            last["t"] = _time.monotonic()
            # On the window thread: a Qt object freed by the collector must be destroyed on it
            # (from another thread that crashes the app); minimized, the short pause isn't seen
            QTimer.singleShot(0, lambda: memory_collector.collect(reason="window minimized"))

    win.visibilityChanged.connect(_on_visibility)

    # Also when the app has been left alone (another app in front, or no input for 10 minutes), at most
    # every 30 minutes: without ever minimizing, the full cleanup never ran
    def _away_cleanup():
        from PySide6.QtCore import Qt as _Qt
        now = _time.monotonic()
        if now - last["t"] < 1800:
            return
        if getattr(getattr(app_bridge, "downloader", None), "_is_running", False):
            return
        if app.applicationState() == _Qt.ApplicationActive and _seconds_without_input() < 600:
            return
        last["t"] = now
        memory_collector.collect(reason="app left alone")

    away_timer = QTimer(app)
    away_timer.setInterval(5 * 60 * 1000)
    away_timer.timeout.connect(_away_cleanup)
    away_timer.start()


def _seconds_without_input() -> float:
    """How long the computer has had no keyboard / mouse input (Windows; elsewhere 0: unknown)."""
    if sys.platform != "win32":
        return 0.0
    try:
        import ctypes

        class _LastInput(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
        info = _LastInput()
        info.cbSize = ctypes.sizeof(_LastInput)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return 0.0
        return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0
    except Exception:
        return 0.0


def main():
    _install_qt_message_handler()

    # Handle Ctrl+C gracefully
    signal.signal(signal.SIGINT, lambda *args: QApplication.quit())

    app = QApplication(_CLEAN_ARGV)
    app.setApplicationName("PawchiveDownloader")
    app.setOrganizationName("PawchiveProject")
    if hasattr(app, "setDesktopFileName"):
        flatpak_id = os.environ.get("FLATPAK_ID", "").strip()
        app.setDesktopFileName(f"{flatpak_id}.desktop" if flatpak_id else "pawchive.desktop")

    # Configure Qt Quick graphics backend (honors --software-render and probes OpenGL/EGL on Linux
    # so broken or mismatched GPU drivers fall back cleanly to software rendering instead of SIGABRT)
    configure_qt_graphics_backend(
        app,
        force_software=_FORCE_SOFTWARE_RENDER,
        on_log=lambda lvl, msg: logger.log(msg, lvl, "system"),
    )

    # Periodic heartbeat timer to allow Python signal handling in Qt event loop
    sig_timer = QTimer()
    sig_timer.start(300)
    sig_timer.timeout.connect(lambda: None)

    from core.path_utils import get_base_dir
    base_dir = get_base_dir()

    # Search for app icon (prefer pawchive.png for Linux desktop integration, fallback to icon.png)
    icon_candidates = [
        os.path.join(base_dir, "assets", "pawchive.png"),
        os.path.join(base_dir, "assets", "icon.png"),
        os.path.join(base_dir, "pawchive.png"),
        os.path.join(base_dir, "icon.png"),
    ]
    for icp in icon_candidates:
        if os.path.exists(icp):
            app.setWindowIcon(QIcon(icp))
            break

    from bridge.translation_manager import TranslationManager
    app_bridge = AppBridge()
    app_bridge.archive_manager.start_maintenance()      # weekly check + safety copy, a while after start

    locales_dir = os.path.join(base_dir, "locales")
    translation_manager = TranslationManager(locales_dir=locales_dir, initial_language=app_bridge.language)
    app_bridge.languageChanged.connect(lambda: translation_manager.setLanguage(app_bridge.language))

    from bridge.updater_bridge import UpdaterBridge
    updater_bridge = UpdaterBridge()

    from PySide6.QtQuickControls2 import QQuickStyle

    engine = QQmlApplicationEngine()
    style_dir = os.path.join(base_dir, "qml", "style")
    if os.path.exists(style_dir):
        engine.addImportPath(style_dir)
        QQuickStyle.setFallbackStyle("Basic")
        QQuickStyle.setStyle("PawchiveStyle")

    engine.rootContext().setContextProperty("appBridge", app_bridge)
    engine.rootContext().setContextProperty("decompressorBridge", app_bridge.decompressorBridge)
    engine.rootContext().setContextProperty("telegramBridge", app_bridge.telegramBridge)
    engine.rootContext().setContextProperty("updaterBridge", updater_bridge)
    engine.rootContext().setContextProperty("Lang", translation_manager)

    from bridge.thumbnail_provider import FrameProvider, FullImageProvider, RemoteThumbProvider, ThumbnailProvider
    engine.addImageProvider("thumb", ThumbnailProvider())
    engine.addImageProvider("full", FullImageProvider())   # image viewer: AVIF / mis-named files via Pillow
    engine.addImageProvider("frame", FrameProvider())      # animations Qt can't play (APNG, animated AVIF)
    engine.addImageProvider("remotethumb", RemoteThumbProvider())  # browser CDN thumbnails w/ headers + silent 404 fallback

    from bridge.gallery_tools_bridge import GalleryToolsBridge
    gallery_tools_bridge = GalleryToolsBridge(app_bridge, getattr(app_bridge, "_watchlist_manager", None))
    engine.rootContext().setContextProperty("galleryTools", gallery_tools_bridge)

    from bridge.gallery_updates import GalleryUpdates
    gallery_updates = GalleryUpdates(app_bridge, getattr(app_bridge, "_watchlist_manager", None))
    engine.rootContext().setContextProperty("galleryUpdates", gallery_updates)

    from bridge.gallery_archive_bridge import GalleryArchiveBridge
    gallery_archive_bridge = GalleryArchiveBridge(app_bridge, gallery_tools_bridge)
    engine.rootContext().setContextProperty("galleryArchiveBridge", gallery_archive_bridge)

    from bridge.browser_bridge import BrowserBridge
    browser_bridge = BrowserBridge(app_bridge=app_bridge)
    engine.rootContext().setContextProperty("browserBridge", browser_bridge)

    from bridge.visual_sorter_bridge import VisualSorterBridge
    visual_sorter_bridge = VisualSorterBridge(
        app_bridge=app_bridge,
        gallery_tools_bridge=gallery_tools_bridge,
    )
    engine.rootContext().setContextProperty("visualSorterBridge", visual_sorter_bridge)

    from bridge.statistics_bridge import StatisticsBridge
    statistics_bridge = StatisticsBridge(app_bridge=app_bridge)
    engine.rootContext().setContextProperty("statisticsBridge", statistics_bridge)

    qml_file = os.path.join(base_dir, "qml", "main.qml")

    logger.info("Initializing Kemono & Pawchive Desktop Suite...", category="system")
    logger.info(f"Loading QML interface from: {qml_file}", category="system")

    # Startup objects (character database, settings, modules) are left out of future cleanups. Done
    # before the window appears: that first full cleanup takes a few hundred ms, and 8 s after start
    # (where it used to run) it froze the window
    from core.memory_collector import memory_collector
    memory_collector.freeze_startup_objects()

    engine.load(QUrl.fromLocalFile(qml_file))

    if not engine.rootObjects():
        logger.error("Failed to load QML interface. The errors above (category 'qt') say why.", category="system")
        logger.end_session("after the window failed to load")
        sys.exit(-1)

    win = engine.rootObjects()[0]
    app_bridge.attach_qml_engine(engine)

    from core.memory_collector import memory_collector
    _setup_memory_management(app, win, app_bridge, memory_collector)
    memory_collector.start()

    # A window that stops responding writes what it was doing to the log
    from core.hang_detector import hang_detector
    hang_detector.start(app)
    app.aboutToQuit.connect(hang_detector.stop)

    def update_screen_hz(target_screen=None):
        scr = target_screen or win.screen() or app.primaryScreen()
        if scr:
            app_bridge.setScreenHz(int(round(scr.refreshRate())))

    update_screen_hz()
    win.screenChanged.connect(update_screen_hz)

    from services.telegram_service import TelegramService
    app.aboutToQuit.connect(app_bridge.onAppClosing)

    # Exit watchdog: Python waits for every download thread before the process ends. If one is
    # stuck in a network call that never returns, the app would linger with no window (#24).
    def _arm_exit_watchdog():
        import threading as _th

        def _force_exit():
            logger.warning("Some background work didn't stop in time; closing the app anyway.", category="system")
            busy = [t.name for t in _th.enumerate() if t is not _th.current_thread() and not t.daemon]
            if busy:
                logger.warning(f"Still running: {', '.join(busy)}", category="system")
            logger.end_session("after 20s wait (background work didn't stop)")
            os._exit(0)

        t = _th.Timer(20.0, _force_exit)
        t.daemon = True
        t.start()

    app.aboutToQuit.connect(_arm_exit_watchdog)
    app.aboutToQuit.connect(memory_collector.stop)
    app.aboutToQuit.connect(TelegramService.instance().stop)

    if "QT_SCALE_FACTOR" in os.environ:
        logger.info(f"UI Scale Factor active: {os.environ['QT_SCALE_FACTOR']}x", category="system")
    logger.success("Application interface initialized successfully.", category="system")
    sys.exit(app.exec())       # the log's closing line is written once background work has stopped


if __name__ == "__main__":
    main()
