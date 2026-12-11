# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller Specification File for Pawchive Downloader
Creates a clean directory layout with all internal binaries tucked inside '_internal'.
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

# Explicitly add binaries from dependencies/ (excluding AI models)
deps_src = os.path.join(project_root, 'dependencies')
for bin_name in ['7za.exe', 'yt-dlp.exe']:
    bin_path = os.path.join(deps_src, bin_name)
    if os.path.exists(bin_path):
        datas.append((bin_path, 'dependencies'))


# Hidden imports required for dynamic loading across PySide6 QML and PyCryptodome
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
    'core.file_timestamp',
    'services.update_proxy',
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

# Optional application icon
icon_path = os.path.join(project_root, 'assets', 'icon.ico')
if not os.path.exists(icon_path):
    icon_path = None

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
    if any(f.lower().startswith(p) and f.lower().endswith(('.dll', '.so', '.dylib')) for p in ['avcodec', 'avformat', 'avutil', 'swresample', 'swscale']):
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

# Safeguard: ensure no AI model files are ever bundled into the build
a.datas = [
    d for d in a.datas
    if not ('dependencies\\models' in d[0] or 'dependencies/models' in d[0] or
            '\\models\\' in d[0] or '/models/' in d[0] or
            d[0].lower().endswith('.onnx') or d[0].lower().endswith('.gguf'))
]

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
    name='Pawchive Downloader',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,              # Disabled: UPX is a major AV/ML false-positive trigger
    console=False,          # Hidden console for clean GUI
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon_path,
    contents_directory='_internal',
    version=os.path.join(project_root, 'version_info.txt'),  # EXE metadata (publisher, version)
)

# 2. Companion updater (QML window). It shares '_internal' with the app and runs from the install
#    folder; files it replaces are moved aside first, which works even while they're in use.
a_updater = Analysis(
    ['updater.py'],
    pathex=[project_root],
    binaries=[],
    datas=[],
    hiddenimports=['services.update_installer', 'services.update_service', 'services.update_proxy', 'services.update_bootstrap',
                   'requests', 'urllib3', 'certifi', 'socks', 'sockshandler',
                   'PySide6.QtGui', 'PySide6.QtQml', 'PySide6.QtQuick', 'PySide6.QtQuickControls2'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'matplotlib', 'scipy', 'pandas', 'unittest', 'pytest', 'IPython', 'notebook'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
pyz_updater = PYZ(a_updater.pure, a_updater.zipped_data, cipher=block_cipher)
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
    icon=icon_path,
    contents_directory='_internal',
    version=os.path.join(project_root, 'version_info_updater.txt'),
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
    upx=False,              # Disabled: UPX is a major AV/ML false-positive trigger
    upx_exclude=[],
    name='Pawchive Downloader',
)
