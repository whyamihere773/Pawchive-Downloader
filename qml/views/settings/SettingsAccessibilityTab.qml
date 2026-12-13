import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../../components"

ColumnLayout {
    id: subTab4Content
    required property var view
    function tr(key, fallback) { return view ? view.tr(key, fallback) : (fallback !== undefined ? fallback : key) }
    visible: subTab4Content.view.currentSubTab === 4
    Layout.fillWidth: true
    spacing: 12

    // 1. Motion & Scrolling (Smooth Scrolling, Scroll Speed, Reduced Motion, Autoplay)
    SettingsAccessibilityMotionCard {
        view: subTab4Content.view
    }

    // 2. Visual & Readability (High Contrast, Scrollbars, Live Font Size, Console, Color-Blind Palette)
    SettingsAccessibilityVisualCard {
        view: subTab4Content.view
    }

    // 3. Input, Focus & Sensory Feedback (Focus Rings, Select-All, Tooltips, Confirm Guard, Audio/Visual, Privacy)
    SettingsAccessibilityInputAudioCard {
        view: subTab4Content.view
    }

    // 4. Language & Display Zoom (UI Scale 100%-250%)
    SettingsLanguageCard {
        view: subTab4Content.view
    }

    // 5. Workspace & Tab Bar Visibility (Customize Visible Top-Level Tabs)
    CardSection {
        Layout.fillWidth: true
        interactive: !subTab4Content.view.isScrolling
        title: tr("section_tab_visibility", "Workspace & Tab Bar Visibility")
        iconText: "🗂️"
        entranceOffsetY: subTab4Content.view.tabEntranceOffsetY
        entranceOpacity: subTab4Content.view.tabEntranceOpacity

        readonly property var disabledList: subTab4Content.view.bridge ? subTab4Content.view.bridge.disabledTabs : []
        function isTabShown(tabKey) {
            if (!disabledList) return true
            return disabledList.indexOf(tabKey) < 0
        }

        ColumnLayout {
            id: tabVisCol
            width: parent.width
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            spacing: 10

            RowLayout {
                Layout.fillWidth: true
                spacing: 8

                Text {
                    text: tr("desc_tab_visibility", "Show or hide optional top-level tabs to keep your workspace clean. 'Downloader' and 'Settings' are always pinned.")
                    font.family: "Segoe UI, sans-serif"
                    font.pixelSize: 11
                    color: "#94A3B8"
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }

                StyledButton {
                    visible: subTab4Content.view.bridge ? (subTab4Content.view.bridge.disabledTabs && subTab4Content.view.bridge.disabledTabs.length > 0) : false
                    text: tr("btn_restore_all_tabs", "Restore All Tabs")
                    iconText: "↺"
                    variant: "outline"
                    implicitHeight: 28
                    onClicked: {
                        if (subTab4Content.view.bridge) subTab4Content.view.bridge.resetDisabledTabs()
                    }
                }
            }

            Flow {
                width: parent.width
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                spacing: 8

                Repeater {
                    model: [
                        { key: "browser", label: "Browser", icon: "🌐", color: "#38BDF8", tip: "Native Online & On-Disk Local Browser" },
                        { key: "queue", label: "Queue", icon: "📋", color: "#38BDF8", tip: "Task queue and download monitoring" },
                        { key: "watchlist", label: "Watchlist", icon: "📌", color: "#A78BFA", tip: "Followed creators and update tracker" },
                        { key: "decompressor", label: "Decompressor", icon: "📦", color: "#38BDF8", tip: "Bulk archive decompression" },
                        { key: "link_vault", label: "Link Vault", icon: "🗝️", color: "#F59E0B", tip: "Harvested cloud links & password resolver" },
                        { key: "scheduler", label: "Scheduler", icon: "⏰", color: "#818CF8", tip: "Automated schedules & Night Owl windows" },
                        { key: "gallery", label: "Gallery", icon: "🖼️", color: "#EC4899", tip: "File Explorer, Media Gallery & Visual Sorter" },
                        { key: "known", label: "Known Series", icon: "🏷️", color: "#34D399", tip: "Known character & series directory rules" },
                        { key: "archive", label: "Archive", icon: "🗃️", color: "#2DD4BF", tip: "Persistent download archive database" },
                        { key: "history", label: "History", icon: "📜", color: "#38BDF8", tip: "Completed downloads & past batch sessions" },
                        { key: "statistics", label: "Statistics", icon: "📊", color: "#38BDF8", tip: "Raw bandwidth, disk size, artists, files & folders telemetry" }
                    ]

                    delegate: FilterCheckbox {
                        readonly property var tb: modelData || ({})
                        readonly property bool shown: subTab4Content.view.bridge ? (subTab4Content.view.bridge.disabledTabs.indexOf(tb.key) < 0) : true
                        label: tb.label
                        iconText: tb.icon
                        activeColor: tb.color || "#38BDF8"
                        tooltip: tb.tip + (shown ? " (Visible — click to hide)" : " (Hidden — click to show)")
                        checked: shown
                        onClicked: {
                            if (subTab4Content.view.bridge) {
                                subTab4Content.view.bridge.setTabDisabled(tb.key, shown)
                            }
                        }
                    }
                }
            }
        }
    }
}
