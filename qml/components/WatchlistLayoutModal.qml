import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "."

// Full-featured settings picker modal for Watchlist Rebuild (Local Layout, Local Processing, Online & Filters).
// Offline tabs run 100% locally; modifying Online options informs the user clearly and lets them pick
// "Download Missing / New Only" or "Wipe & Re-download Whole Artist".
Item {
    id: root
    anchors.fill: parent
    z: 101
    visible: backdrop.opacity > 0.01
    focus: root.isOpen

    property var bridge: null
    property bool isOpen: false
    property bool isAllMode: false
    property bool filteredOnly: true
    property string targetUserId: ""
    property string targetService: ""
    property string targetLabel: ""
    property int activeTab: 0  // 0 = Local Layout, 1 = Local Processing, 2 = Online & Filters

    // Local Layout options
    property bool optSubfolderPerPost: true
    property bool optDatePrefix: true
    property string optDateFolderMode: "none"
    property string optGroupFileType: "none"
    property string optFilenameStyle: "keep_current"
    property string currentSavedFilenameStyle: "post_title"
    property string optFilenameTemplate: "{title} - {orig_name}"
    property bool optFileIndexPrefix: false
    property bool optSeparateByKnown: false
    property bool optTagFolderMode: false
    property bool optMangaMode: false
    property string optRemoveWords: ""
    property bool optSiteInFolderName: true

    // Local Processing options
    property bool optSetFileMtime: false
    property bool optCompressWebp: false
    property string optWebpQuality: "balanced"
    property bool optWriteSidecars: false
    property string optSidecarFormat: "json"
    property string optSidecarScope: "per_file"
    property bool optWriteAudioMetadata: false
    property bool optDeduplicateByHash: false

    // Online / Download options
    property string optOnlineAction: "none"  // "none" | "missing_only" | "full_redownload"
    property string optFileType: "all"
    property string optExactExtensions: ""
    property string optCharacters: ""
    property string optCharacterScope: "title"
    property string optSkipWords: ""
    property bool optSkipArchives: false
    property bool optThumbnailsOnly: false
    property bool optDownloadDms: false
    property bool optDownloadEmbeds: true
    property bool optScanContentImages: true
    property bool optDownloadRevisions: false
    property bool optSavePostMetadata: true
    property bool optSavePostLinks: false
    property bool optSkipPostCovers: false
    property string optPawchiveTempFilesMode: "all"
    property string optDateAfter: ""
    property string optDateBefore: ""
    property string optMinFileSize: ""
    property string optMaxFileSize: ""

    property bool saveAsDefault: false

    function _loadOptions(uid, svc) {
        var o = (root.bridge && root.bridge.getWatchlistLayoutOptions)
            ? root.bridge.getWatchlistLayoutOptions(uid || "", svc || "")
            : ({})
        o = o || ({})
        root.optSubfolderPerPost = o.subfolder_per_post !== undefined ? Boolean(o.subfolder_per_post) : true
        root.optDatePrefix = o.date_prefix !== undefined ? Boolean(o.date_prefix) : true
        root.optDateFolderMode = String(o.date_folder_mode || "none")
        root.optGroupFileType = String(o.group_file_type || "none")
        root.optFilenameStyle = String(o.filename_style || "keep_current")
        root.currentSavedFilenameStyle = String(o.current_filename_style || "post_title")
        root.optFilenameTemplate = String(o.filename_template || "{title} - {orig_name}")
        root.optFileIndexPrefix = Boolean(o.file_index_prefix)
        root.optSeparateByKnown = Boolean(o.separate_by_known)
        root.optTagFolderMode = Boolean(o.tag_folder_mode)
        root.optMangaMode = Boolean(o.manga_mode)
        root.optRemoveWords = String(o.remove_words || "")
        root.optSiteInFolderName = o.site_in_folder_name !== undefined ? Boolean(o.site_in_folder_name) : true

        root.optSetFileMtime = Boolean(o.set_file_mtime_to_post_date)
        root.optCompressWebp = Boolean(o.compress_to_webp)
        root.optWebpQuality = String(o.webp_quality || "balanced")
        root.optWriteSidecars = Boolean(o.write_sidecars)
        root.optSidecarFormat = String(o.sidecar_format || "json")
        root.optSidecarScope = String(o.sidecar_scope || "per_file")
        root.optWriteAudioMetadata = Boolean(o.write_audio_metadata)
        root.optDeduplicateByHash = Boolean(o.deduplicate_by_hash)

        root.optOnlineAction = "none"
        root.optFileType = String(o.file_type || "all")
        root.optExactExtensions = String(o.exact_extensions || "")
        root.optCharacters = String(o.characters || "")
        root.optCharacterScope = String(o.character_scope || "title")
        root.optSkipWords = String(o.skip_words || "")
        root.optSkipArchives = Boolean(o.skip_archives)
        root.optThumbnailsOnly = Boolean(o.download_thumbnails_only)
        root.optDownloadDms = Boolean(o.download_dms)
        root.optDownloadEmbeds = o.download_embeds !== undefined ? Boolean(o.download_embeds) : true
        root.optScanContentImages = o.scan_content_images !== undefined ? Boolean(o.scan_content_images) : true
        root.optDownloadRevisions = Boolean(o.download_revisions)
        root.optSavePostMetadata = o.save_post_metadata !== undefined ? Boolean(o.save_post_metadata) : true
        root.optSavePostLinks = Boolean(o.save_post_links)
        root.optSkipPostCovers = Boolean(o.skip_post_covers)
        root.optPawchiveTempFilesMode = String(o.pawchive_temp_files_mode || "all")
        root.optDateAfter = String(o.date_after || "")
        root.optDateBefore = String(o.date_before || "")
        root.optMinFileSize = String(o.min_file_size || "")
        root.optMaxFileSize = String(o.max_file_size || "")

        root.saveAsDefault = false
        root.activeTab = 0
        localTab.syncTextFields()
        onlineTab.syncTextFields()
        formScroll.contentY = 0
    }

    function openForCreator(uid, svc, creatorName) {
        if (!root.bridge) return
        root.isAllMode = false
        root.filteredOnly = false
        root.targetUserId = String(uid || "")
        root.targetService = String(svc || "")
        var label = String(creatorName || uid || "Creator")
        root.targetLabel = label + (svc ? ("  [" + String(svc).toUpperCase() + "]") : "")
        root._loadOptions(root.targetUserId, root.targetService)
        root.isOpen = true
    }

    function openForAll(filteredOnly, scopeLabel) {
        if (!root.bridge) return
        root.isAllMode = true
        root.filteredOnly = Boolean(filteredOnly)
        root.targetUserId = ""
        root.targetService = ""
        root.targetLabel = scopeLabel ? String(scopeLabel) : (root.filteredOnly ? "Filtered Watchlist Creators" : "All Watchlist Creators")
        root._loadOptions("", "")
        root.isOpen = true
    }

    function close() {
        root.isOpen = false
    }

    function markOnlineOptionEdited() {
        if (root.optOnlineAction === "none") {
            root.optOnlineAction = "missing_only"
        }
    }

    function _formatFilenameStyleLabel(val) {
        var map = {
            "post_title": "Post Title - Original",
            "original": "Original Filename Only",
            "date_post_title": "Date - Post Title - Original",
            "date_based": "Date Numbering",
            "post_title_global_numbering": "Global Index + Post Title",
            "custom": "Custom Template"
        }
        return map[val] || val
    }

    function _stripRemoveWords(text) {
        if (!root.optRemoveWords || !text) return text
        var out = text
        var tokens = root.optRemoveWords.split(",")
        for (var i = 0; i < tokens.length; i++) {
            var w = tokens[i].trim()
            if (w) {
                var esc = w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
                out = out.replace(new RegExp(esc, "gi"), "")
            }
        }
        out = out.replace(/\s{2,}/g, " ").replace(/^[\s\-_.]+|[\s\-_.]+$/g, "")
        return out || text
    }

    function buildPreviewPath() {
        var parts = []
        var baseName = root.isAllMode
            ? "DemoCreator"
            : (root.targetLabel ? root.targetLabel.replace(/\s+\[[^\]]+\]$/, "") : "DemoCreator")
        var svcTag = root.isAllMode ? "patreon" : (root.targetService ? root.targetService.toLowerCase() : "patreon")
        parts.push(root.optSiteInFolderName ? (baseName + " [" + svcTag + "]") : baseName)

        if (root.optSeparateByKnown) parts.push("KnownCharacter")
        if (root.optTagFolderMode) parts.push("FeaturedTag")
        if (root.optGroupFileType === "creator") parts.push("Images")

        if (root.optDateFolderMode === "year") {
            parts.push("2026")
        } else if (root.optDateFolderMode === "month") {
            parts.push("2026-03")
        } else if (root.optDateFolderMode === "year_month") {
            parts.push("2026")
            parts.push("03 - March")
        }

        if (root.optSubfolderPerPost) {
            var postTitle = root._stripRemoveWords("Sample Post")
            if (root.optMangaMode) postTitle = "001 - " + postTitle
            parts.push(root.optDatePrefix ? ("[2026-03-15] " + postTitle) : postTitle)
        }

        if (root.optGroupFileType === "post") parts.push("Images")

        var ext = root.optCompressWebp ? ".webp" : ".png"
        var origName = "sample_photo" + ext
        var fname = origName
        var st = root.optFilenameStyle
        if (root.optMangaMode && st !== "keep_current" && (st === "post_title" || st === "original")) {
            fname = "001" + ext
        } else if (st === "date_post_title") {
            fname = "2026-03-15 - Sample Post - " + origName
        } else if (st === "date_based") {
            fname = "2026-03-15_001_01" + ext
        } else if (st === "post_title_global_numbering") {
            fname = "001_Sample Post_01" + ext
        } else if (st === "custom") {
            var tpl = (root.optFilenameTemplate || "{title} - {orig_name}").trim()
            fname = tpl
                .replace(/\{post_id\}/g, "12345")
                .replace(/\{artist\}/g, "DemoCreator")
                .replace(/\{service\}/g, svcTag)
                .replace(/\{user_id\}/g, "12345")
                .replace(/\{title\}/g, "Sample Post")
                .replace(/\{caption\}/g, "Sample Post")
                .replace(/\{date\}/g, "2026-03-15")
                .replace(/\{year\}/g, "2026")
                .replace(/\{month\}/g, "03")
                .replace(/\{day\}/g, "15")
                .replace(/\{orig_name\}/g, origName)
                .replace(/\{name\}/g, "sample_photo")
                .replace(/\{ext\}/g, ext)
                .replace(/\{file_index\}/g, "01")
                .replace(/\{post_index\}/g, "001")
                .replace(/\{seq_idx\}/g, "001")
                .replace(/\{folder_index\}/g, "001")
            if (fname.indexOf(".") < 0) fname += ext
        }

        if (root.optFileIndexPrefix && st !== "keep_current" && st !== "custom") {
            fname = "001_" + fname
        }
        var dotIdx = fname.lastIndexOf(".")
        if (dotIdx > 0 && root.optRemoveWords) {
            fname = root._stripRemoveWords(fname.substring(0, dotIdx)) + fname.substring(dotIdx)
        }

        parts.push(fname)
        return parts.join("/")
    }

    function applyLayout() {
        if (!root.bridge) return
        var payload = {
            subfolder_per_post: root.optSubfolderPerPost,
            date_prefix: root.optDatePrefix,
            date_folder_mode: root.optDateFolderMode,
            group_file_type: root.optGroupFileType,
            filename_style: root.optFilenameStyle,
            filename_template: root.optFilenameTemplate,
            file_index_prefix: (root.optFilenameStyle === "keep_current") ? false : root.optFileIndexPrefix,
            separate_by_known: root.optSeparateByKnown,
            tag_folder_mode: root.optTagFolderMode,
            manga_mode: root.optMangaMode,
            remove_words: root.optRemoveWords,
            site_in_folder_name: root.optSiteInFolderName,
            set_file_mtime_to_post_date: root.optSetFileMtime,
            compress_to_webp: root.optCompressWebp,
            webp_quality: root.optWebpQuality,
            write_sidecars: root.optWriteSidecars,
            sidecar_format: root.optSidecarFormat,
            sidecar_scope: root.optSidecarScope,
            write_audio_metadata: root.optWriteAudioMetadata,
            deduplicate_by_hash: root.optDeduplicateByHash,
            online_action: root.optOnlineAction,
            file_type: root.optFileType,
            exact_extensions: root.optExactExtensions,
            characters: root.optCharacters,
            character_scope: root.optCharacterScope,
            skip_words: root.optSkipWords,
            skip_archives: root.optSkipArchives,
            download_thumbnails_only: root.optThumbnailsOnly,
            download_dms: root.optDownloadDms,
            download_embeds: root.optDownloadEmbeds,
            scan_content_images: root.optScanContentImages,
            download_revisions: root.optDownloadRevisions,
            save_post_metadata: root.optSavePostMetadata,
            save_post_links: root.optSavePostLinks,
            skip_post_covers: root.optSkipPostCovers,
            pawchive_temp_files_mode: root.optPawchiveTempFilesMode,
            date_after: root.optDateAfter,
            date_before: root.optDateBefore,
            min_file_size: root.optMinFileSize,
            max_file_size: root.optMaxFileSize
        }
        var saveFlag = root.saveAsDefault
        var allMode = root.isAllMode
        var filtOnly = root.filteredOnly
        var uid = root.targetUserId
        var svc = root.targetService
        root.close()
        if (allMode) {
            root.bridge.reorganizeAllWatchlistWithOptions(filtOnly, payload, saveFlag)
        } else {
            root.bridge.reorganizeWatchlistArtistWithOptions(uid, svc, payload, saveFlag)
        }
    }

    Keys.onEscapePressed: root.close()

    // Backdrop with smooth fade (instant when Disable All Animations is ON)
    Rectangle {
        id: backdrop
        readonly property bool _noAnim: (typeof appBridge !== "undefined" && appBridge && appBridge.disableAllAnimations) ? true : false
        anchors.fill: parent
        color: "#AA04060A"
        opacity: root.isOpen ? 1.0 : 0.0
        Behavior on opacity { NumberAnimation { duration: backdrop._noAnim ? 0 : 180; easing.type: Easing.OutCubic } }
        MouseArea {
            anchors.fill: parent
            hoverEnabled: true
            onClicked: root.close()
        }
    }

    // Modal card with Newtonian spring entrance (instant when Disable All Animations is ON)
    Rectangle {
        id: cardRect
        anchors.centerIn: parent
        width: Math.min(640, Math.max(280, parent.width - 24))
        height: Math.min(720, Math.max(320, parent.height - 24))
        readonly property bool isNarrow: width < 490
        radius: 12
        color: "#0E111B"
        border.color: root.optOnlineAction === "full_redownload" ? "#7F1D1D" : "#1F3B37"
        border.width: 1
        opacity: root.isOpen ? 1.0 : 0.0
        scale: backdrop._noAnim ? 1.0 : (root.isOpen ? 1.0 : 0.92)
        transformOrigin: Item.Center

        Behavior on opacity { NumberAnimation { duration: backdrop._noAnim ? 0 : 160; easing.type: Easing.OutCubic } }
        Behavior on border.color { ColorAnimation { duration: backdrop._noAnim ? 0 : 160 } }
        Behavior on scale {
            enabled: !backdrop._noAnim
            SpringAnimation { spring: 4.0; damping: 0.36; mass: 0.85; epsilon: 0.004 }
        }

        MouseArea { anchors.fill: parent }

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: cardRect.isNarrow ? 12 : 18
            spacing: 10

            // Header
            RowLayout {
                Layout.fillWidth: true
                spacing: 10

                Text { text: "🗂️"; font.pixelSize: 18 }

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 1
                    Text {
                        Layout.fillWidth: true
                        text: "Rebuild Settings & Layout"
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 16
                        font.weight: 700
                        color: "#F8FAFC"
                        elide: Text.ElideRight
                    }
                    Text {
                        Layout.fillWidth: true
                        text: root.targetLabel
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 11
                        color: "#5EEAD4"
                        elide: Text.ElideRight
                    }
                }

                StyledButton {
                    text: "\u2715"
                    variant: "ghost"
                    implicitWidth: 32
                    implicitHeight: 32
                    onClicked: root.close()
                }
            }

            // 3-Tab Switcher (wraps cleanly on ultra-narrow windows)
            Flow {
                id: tabFlow
                Layout.fillWidth: true
                spacing: 6

                Repeater {
                    model: [
                        { idx: 0, label: "🗂️ Local Layout", accent: "#10B981" },
                        { idx: 1, label: "⚙️ Local Processing", accent: "#38BDF8" },
                        { idx: 2, label: "🌐 Online & Filters", accent: "#A78BFA" }
                    ]
                    delegate: Rectangle {
                        required property var modelData
                        readonly property bool selected: root.activeTab === modelData.idx
                        readonly property bool showOnlineBadge: modelData.idx === 2 && root.optOnlineAction !== "none"
                        height: 30
                        implicitWidth: tabLbl.implicitWidth + (showOnlineBadge ? 26 : 18)
                        width: tabFlow.width > 0 ? Math.min(implicitWidth, tabFlow.width) : implicitWidth
                        clip: true
                        radius: 7
                        color: selected ? "#162033" : (tabMa.containsMouse ? "#131927" : "#0B0E17")
                        border.color: selected ? modelData.accent : "#1E2638"
                        border.width: selected ? 1.2 : 1
                        Behavior on color { ColorAnimation { duration: 120 } }
                        Behavior on border.color { ColorAnimation { duration: 120 } }
                        scale: tabMa.pressed ? 0.95 : 1.0
                        Behavior on scale { SpringAnimation { spring: 4.5; damping: 0.35; mass: 0.8; epsilon: 0.005 } }

                        Row {
                            anchors.centerIn: parent
                            spacing: 5
                            Text {
                                id: tabLbl
                                text: modelData.label
                                font.family: "Segoe UI, sans-serif"
                                font.pixelSize: 11
                                font.weight: selected ? Font.Bold : Font.Medium
                                color: selected ? "#F8FAFC" : "#94A3B8"
                                anchors.verticalCenter: parent.verticalCenter
                            }
                            Rectangle {
                                visible: showOnlineBadge
                                width: 7
                                height: 7
                                radius: 4
                                anchors.verticalCenter: parent.verticalCenter
                                color: root.optOnlineAction === "full_redownload" ? "#EF4444" : "#38BDF8"
                            }
                        }

                        MouseArea {
                            id: tabMa
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                root.activeTab = modelData.idx
                                formScroll.contentY = 0
                            }
                        }
                    }
                }
            }

            // Scrollable Active Tab Body
            SmoothFlickable {
                id: formScroll
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                contentWidth: width
                contentHeight: tabStack.implicitHeight + 6

                ColumnLayout {
                    id: tabStack
                    width: Math.max(200, formScroll.width - 8)
                    spacing: 10

                    WatchlistLayoutLocalTab {
                        id: localTab
                        Layout.fillWidth: true
                        visible: root.activeTab === 0
                        modal: root
                        isNarrow: cardRect.isNarrow
                    }

                    WatchlistLayoutProcessTab {
                        id: processTab
                        Layout.fillWidth: true
                        visible: root.activeTab === 1
                        modal: root
                        isNarrow: cardRect.isNarrow
                    }

                    WatchlistLayoutOnlineTab {
                        id: onlineTab
                        Layout.fillWidth: true
                        visible: root.activeTab === 2
                        modal: root
                        isNarrow: cardRect.isNarrow
                    }
                }
            }

            // Compact Live Example Path Preview
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: previewCol.implicitHeight + 14
                radius: 7
                color: "#091817"
                border.color: "#0F766E"
                border.width: 1

                ColumnLayout {
                    id: previewCol
                    anchors.fill: parent
                    anchors.margins: 7
                    spacing: 2

                    Text {
                        text: "EXAMPLE OUTPUT PATH"
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 10
                        font.weight: 700
                        color: "#34D399"
                    }
                    Text {
                        objectName: "layoutPreviewPathText"
                        Layout.fillWidth: true
                        text: root.buildPreviewPath()
                        font.family: "Consolas, monospace"
                        font.pixelSize: 11
                        color: "#CCFBF1"
                        wrapMode: Text.WrapAnywhere
                    }
                }
            }

            // Always-visible Online Action Warning Strip when an online mode is active
            Rectangle {
                objectName: "layoutOnlineWarningStrip"
                Layout.fillWidth: true
                visible: root.optOnlineAction !== "none"
                implicitHeight: warnText.implicitHeight + 12
                radius: 7
                color: root.optOnlineAction === "full_redownload" ? "#2A1215" : "#0D2033"
                border.color: root.optOnlineAction === "full_redownload" ? "#EF4444" : "#0284C7"
                border.width: 1

                Text {
                    id: warnText
                    anchors.fill: parent
                    anchors.margins: 6
                    text: root.optOnlineAction === "full_redownload"
                        ? "⚠️ Online mode: Existing files will be deleted and the whole artist will be re-downloaded with these settings."
                        : "🌐 Online mode: Local layout runs first, then only missing/new files not already on disk will be downloaded."
                    font.family: "Segoe UI, sans-serif"
                    font.pixelSize: 10
                    font.weight: 600
                    color: root.optOnlineAction === "full_redownload" ? "#FCA5A5" : "#BAE6FD"
                    wrapMode: Text.WordWrap
                }
            }

            // Save Settings toggle
            RowLayout {
                Layout.fillWidth: true
                spacing: 10

                StyledSwitch {
                    objectName: "layoutSaveAsDefaultSwitch"
                    checked: root.saveAsDefault
                    accentColor: "#A78BFA"
                    onToggled: function(val) { root.saveAsDefault = val }
                }

                Text {
                    Layout.fillWidth: true
                    text: root.isAllMode
                        ? "Also save these settings as my Global defaults"
                        : "Also save these settings as custom settings for this creator"
                    font.family: "Segoe UI, sans-serif"
                    font.pixelSize: 11
                    color: "#CBD5E1"
                    wrapMode: Text.WordWrap
                }
            }

            Rectangle { Layout.fillWidth: true; height: 1; color: "#1E2638" }

            // Footer Buttons
            RowLayout {
                Layout.fillWidth: true
                spacing: 8

                Item { Layout.fillWidth: true; visible: !cardRect.isNarrow }

                StyledButton {
                    Layout.fillWidth: cardRect.isNarrow
                    text: "Cancel"
                    variant: "outline"
                    implicitHeight: 36
                    onClicked: root.close()
                }

                StyledButton {
                    id: confirmBtn
                    objectName: "confirmWatchlistLayoutRebuildBtn"
                    Layout.fillWidth: cardRect.isNarrow
                    text: root.optOnlineAction === "full_redownload"
                        ? (root.isAllMode ? "Wipe & Re-download All" : "Wipe & Re-download Artist")
                        : (root.optOnlineAction === "missing_only"
                            ? "Rebuild & Download Missing"
                            : "Rebuild Local Layout")
                    iconText: root.optOnlineAction === "full_redownload"
                        ? "🔄"
                        : (root.optOnlineAction === "missing_only" ? "⬇️" : "🗂️")
                    variant: root.optOnlineAction === "full_redownload"
                        ? "danger"
                        : (root.optOnlineAction === "missing_only" ? "primary" : "success")
                    implicitHeight: 36
                    onClicked: root.applyLayout()
                }
            }
        }
    }
}
