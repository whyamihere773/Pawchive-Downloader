# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller Specification File for Pawchive Downloader (Linux / CachyOS / Arch)
Builds a native Linux ELF binary with clean '_internal' layout and bundled QML/locale assets.
"""

import sys
import os

block_cipher = None

project_root = os.path.abspath(SPECPATH)

# Bundled data files (source_path, target_subfolder)
datas = [
    (os.path.join(project_root, 'qml'), 'qml'),
    (os.path.join(project_root, 'assets'), 'assets'),
    (os.path.join(project_root, 'locales'), 'locales'),
    (os.path.join(project_root, 'config', 'settings.example.json'), 'config'),
]

# Explicitly add Linux binaries from dependencies/ if present (never bundle Windows .exe tools on Linux)
deps_src = os.path.join(project_root, 'dependencies')
for bin_name in ['7za', 'yt-dlp']:
    bin_path = os.path.join(deps_src, bin_name)
    if os.path.exists(bin_path):
        datas.append((bin_path, 'dependencies'))

# Hidden imports required for dynamic loading across PySide6 QML, PyCryptodome, and core services
hidden_imports = [
    # PySide6 Qt Quick / QML modules
    'PySide6.QtCore',
    'PySide6.QtGui',
    'PySide6.QtWidgets',
    'PySide6.QtQml',
    'PySide6.QtQuick',
    'PySide6.QtQuickControls2',
    'PySide6.QtNetwork',
    'PySide6.QtOpenGL',
    'PySide6.QtSvg',
    'PySide6.QtMultimedia',
    'PySide6.QtMultimediaWidgets',
    'PySide6.QtWebEngineCore',
    'PySide6.QtWebEngineWidgets',
    'PySide6.QtWebEngineQuick',

    # Cryptography (pycryptodome) for Mega.nz AES-CTR decryption
    'Crypto',
    'Crypto.Cipher',
    'Crypto.Cipher.AES',
    'Crypto.Util',
    'Crypto.Util.Padding',
    'Crypto.Util.strxor',
    'Crypto.Random',

    # Network, imaging, and external cloud services
    'gdown',
    'requests',
    'urllib3',
    'certifi',
    'socks',
    'sockshandler',
    'curl_cffi',         # Browser TLS impersonation for direct platforms (Patreon/Fanbox/SubscribeStar)
    'brotli',            # Pawchive replies in Brotli; without it every Pawchive request failed
    'PIL',
    'PIL.Image',
    'PIL.WebPImagePlugin',
    'PIL.AvifImagePlugin',

    # Internal core, bridge, and service packages
    'core',
    'core.path_utils',
    'core.logger',
    'core.parser',
    'core.filter_engine',
    'core.post_links_writer',
    'core.api_client',
    'core.downloader',
    'core.session_manager',
    'core.recovery_manager',
    'core.memory_collector',
    'core.crypto_utils',
    'core.link_vault_manager',
    'core.storage_pool_manager',
    'core.task_scheduler',
    'core.known_manager',
    'core.archive_manager',
    'core.archive_rebuilder',
    'core.archive_rebuild_journal',
    'core.graphics_backend',
    'core.local_library',
    'core.hardware_detector',
    'core.ai_semantic_matcher',
    'core.ai_reasoner',
    'core.text_utils',
    'core.post_metadata_fetcher',
    'core.video_fingerprinter',
    'services',
    'services.cookie_importer',
    'services.cloud_downloader',
    'services.link_extractor',
    'services.model_manager',
    'services.ytdlp_manager',
    'services.batch_loader',
    'services.multipart_downloader',
    'services.bunkr_client',
    'services.erome_client',
    'services.nhentai_client',
    'services.text_exporter',
    'services.bulk_decompressor',
    'services.media_compressor',
    'services.ffmpeg_manager',
    'services.report_generator',
    'services.telegram_service',
    'bridge',
    'bridge.app_bridge',
    'bridge.log_model',
    'bridge.queue_model',
    'bridge.known_model',
    'bridge.watchlist_model',
    'bridge.decompressor_bridge',
    'bridge.telegram_bridge',
    'core.audio_tagger',
    'mutagen',
    'telethon',
    'qrcode',
]

# Automatically register all internal submodules across core/, bridge/, and services/ (Rule 1 plug-and-play)
for _pkg_dir in ('core', 'bridge', 'services'):
    _pkg_root = os.path.join(project_root, _pkg_dir)
    if not os.path.isdir(_pkg_root):
        continue
    for _root, _dirs, _files in os.walk(_pkg_root):
        _dirs[:] = [d for d in _dirs if d != '__pycache__']
        for _fn in _files:
            if not _fn.endswith('.py'):
                continue
            _rel = os.path.relpath(os.path.join(_root, _fn), project_root)
            _mod = _rel[:-3].replace(os.sep, '.')
            if _mod.endswith('.__init__'):
                _mod = _mod[:-9]
            if _mod and _mod not in hidden_imports:
                hidden_imports.append(_mod)

# Ensure QtMultimedia backend plugins and FFmpeg shared libraries are bundled
import PySide6
pyside_dir = os.path.dirname(PySide6.__file__)
multimedia_plugins_dir = os.path.join(pyside_dir, 'plugins', 'multimedia')
extra_binaries = []
if os.path.isdir(multimedia_plugins_dir):
    for f in os.listdir(multimedia_plugins_dir):
        if f.lower().endswith(('.dll', '.so', '.dylib')):
            extra_binaries.append((os.path.join(multimedia_plugins_dir, f), os.path.join('PySide6', 'plugins', 'multimedia')))

for f in os.listdir(pyside_dir):
    if any(f.lower().startswith(p) and ('.so' in f.lower() or f.lower().endswith('.dylib')) for p in ['libavcodec', 'libavformat', 'libavutil', 'libswresample', 'libswscale']):
        extra_binaries.append((os.path.join(pyside_dir, f), 'PySide6'))

a = Analysis(
    ['main.py'],
    pathex=[project_root],
    binaries=extra_binaries,
    datas=datas,
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'tkinter',
        'matplotlib',
        'scipy',
        'pandas',
        'unittest',
        'pytest',
        'IPython',
        'notebook',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

# Safeguard: ensure no AI model weights or test cache are bundled into the binary
a.datas = [
    d for d in a.datas
    if not ('dependencies/models' in d[0] or 'dependencies\\models' in d[0] or
            '/models/' in d[0] or '\\models\\' in d[0] or
            d[0].lower().endswith('.onnx') or d[0].lower().endswith('.gguf'))
]

# Strip host-ABI-sensitive Linux system libraries from _internal/ so the host distro
# (CachyOS, Arch, Fedora, Debian, Ubuntu, openSUSE) provides its own matching Mesa/NVIDIA
# OpenGL/EGL drivers, libstdc++/libgcc_s, Fontconfig, GTK/GLib, D-Bus, systemd, and Kerberos.
# Bundling Ubuntu 22.04 copies causes EGL SIGABRT crashes and 40+ Fontconfig errors on newer distros.
_HOST_SYSTEM_LIB_PREFIXES = (
    # C / C++ runtime (must match host Mesa/DRI drivers)
    'libstdc++.so', 'libgcc_s.so', 'libc.so', 'libm.so', 'libdl.so', 'librt.so',
    'libpthread.so', 'ld-linux',
    # GPU / OpenGL / EGL / Vulkan / DRM / GBM / Wayland / core X11
    'libgl.so', 'libglx.so', 'libglx_mesa.so', 'libgldispatch.so',
    'libegl.so', 'libegl_mesa.so', 'libglesv1_cm.so', 'libglesv2.so', 'libopengl.so',
    'libdrm', 'libgbm.so', 'libvulkan.so',
    'libwayland-client.so', 'libwayland-cursor.so', 'libwayland-egl.so', 'libwayland-server.so',
    'libx11.so', 'libx11-xcb.so', 'libxcb.so.', 'libxcb-glx.so', 'libxcb-dri',
    # Fontconfig / Freetype / Expat / HarfBuzz (fixes Fontconfig xsi:nil warnings)
    'libfontconfig.so', 'libfreetype.so', 'libexpat.so', 'libharfbuzz.so',
    # Desktop / Portal / Systemd / Kerberos / Audio / Core OS libraries
    'libgtk-3.so', 'libgdk-3.so', 'libgtk-4.so', 'libgdk_pixbuf',
    'libglib-2.0.so', 'libgio-2.0.so', 'libgobject-2.0.so', 'libgmodule-2.0.so', 'libgthread-2.0.so',
    'libpango', 'libcairo', 'libatk',
    'libdbus-1.so', 'libsystemd.so', 'libudev.so',
    'libgssapi_krb5.so', 'libkrb5', 'libk5crypto.so', 'libcom_err.so', 'libkeyutils.so',
    'libresolv.so', 'libselinux.so', 'libmount.so', 'libblkid.so', 'libuuid.so',
    'libasound.so', 'libpulse', 'libpipewire',
    'libreadline.so', 'libtinfo.so', 'libncurses', 'libz.so', 'libzstd.so',
)


def _keep_linux_binary(entry):
    dest_name = str(entry[0] or '').replace('\\', '/')
    src_path = str(entry[1] or '').replace('\\', '/')
    base = os.path.basename(dest_name).lower()
    # Always preserve PySide6 / shiboken6 / Qt6 / bundled FFmpeg libs inside PySide6
    if dest_name.startswith(('PySide6/', 'shiboken6/')) or '/PySide6/' in src_path or '/shiboken6/' in src_path:
        return True
    if base.startswith(('libqt6', 'libpyside6', 'libshiboken6', 'libpython', 'libxkbcommon')):
        return True
    # Keep Qt XCB extension helpers (many distros lack libxcb-cursor0 out of the box)
    if base.startswith((
        'libxcb-cursor', 'libxcb-icccm', 'libxcb-keysyms', 'libxcb-image',
        'libxcb-render-util', 'libxcb-xinerama', 'libxcb-shape', 'libxcb-xkb',
    )):
        return True
    return not any(base.startswith(pref) for pref in _HOST_SYSTEM_LIB_PREFIXES)


a.binaries = [b for b in a.binaries if _keep_linux_binary(b)]

pyz = PYZ(
    a.pure,
    a.zipped_data,
    cipher=block_cipher
)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='pawchive',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    contents_directory='_internal',
)

# 2. Companion updater (QML window). Shares '_internal' with the app and runs from the install
#    folder; Linux lets it replace files that are in use.
a_updater = Analysis(
    ['updater.py'],
    pathex=[project_root],
    binaries=[],
    datas=[],
    hiddenimports=['services.update_installer', 'services.update_service', 'services.update_proxy', 'services.update_bootstrap', 'core.graphics_backend',
                   'requests', 'urllib3', 'certifi', 'socks', 'sockshandler',
                   'PySide6.QtGui', 'PySide6.QtQml', 'PySide6.QtQuick', 'PySide6.QtQuickControls2'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'tkinter', 'matplotlib', 'scipy', 'pandas', 'unittest', 'pytest', 'IPython', 'notebook'
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

a_updater.binaries = [b for b in a_updater.binaries if _keep_linux_binary(b)]

pyz_updater = PYZ(
    a_updater.pure,
    a_updater.zipped_data,
    cipher=block_cipher
)

exe_updater = EXE(
    pyz_updater,
    a_updater.scripts,
    [],
    exclude_binaries=True,
    name='updater',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    contents_directory='_internal',
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    exe_updater,
    a_updater.binaries,
    a_updater.zipfiles,
    a_updater.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='pawchive-downloader',
)

