import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "."

// Tab 2 of WatchlistLayoutModal: Offline Local File Processing & Metadata options.
ColumnLayout {
    id: tabRoot
    required property var modal
    required property bool isNarrow
    spacing: 10

    // Section 1: Compression & Deduplication
    Rectangle {
        Layout.fillWidth: true
        implicitHeight: mediaCol.implicitHeight + 20
        radius: 8
        color: "#121726"
        border.color: "#1E2638"
        border.width: 1

        ColumnLayout {
            id: mediaCol
            anchors.fill: parent
            anchors.margins: 10
            spacing: 10

            Text {
                text: "LOCAL FILE PROCESSING (OFFLINE)"
                font.family: "Segoe UI, sans-serif"
                font.pixelSize: 11
                font.weight: 700
                color: "#34D399"
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                StyledSwitch {
                    objectName: "layoutCompressWebpSwitch"
                    checked: tabRoot.modal.optCompressWebp
                    accentColor: "#10B981"
                    onToggled: function(val) { tabRoot.modal.optCompressWebp = val }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 1
                    Text {
                        Layout.fillWidth: true
                        text: "Compress Existing Images to WebP"
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 12
                        font.weight: 600
                        color: "#E2E8F0"
                        wrapMode: Text.WordWrap
                    }
                    Text {
                        Layout.fillWidth: true
                        text: "Converts local JPG/PNG/BMP images to WebP when smaller and updates your Archive database."
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 10
                        color: "#94A3B8"
                        wrapMode: Text.WordWrap
                    }
                }
            }

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 4
                visible: tabRoot.modal.optCompressWebp
                Text {
                    Layout.fillWidth: true
                    text: "WebP Compression Quality"
                    font.family: "Segoe UI, sans-serif"
                    font.pixelSize: 11
                    color: "#CBD5E1"
                }
                StyledComboBox {
                    objectName: "layoutWebpQualityCombo"
                    Layout.fillWidth: true
                    value: tabRoot.modal.optWebpQuality
                    model: [
                        { text: "Lossless (Exact Pixels)", value: "lossless" },
                        { text: "High (92%)", value: "high" },
                        { text: "Balanced (85%)", value: "balanced" },
                        { text: "Small (75%)", value: "small" },
                        { text: "Smallest (65%)", value: "smallest" }
                    ]
                    onValuePicked: function(val) { tabRoot.modal.optWebpQuality = String(val) }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                StyledSwitch {
                    objectName: "layoutDeduplicateHashSwitch"
                    checked: tabRoot.modal.optDeduplicateByHash
                    accentColor: "#10B981"
                    onToggled: function(val) { tabRoot.modal.optDeduplicateByHash = val }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 1
                    Text {
                        Layout.fillWidth: true
                        text: "Remove Byte-Identical Duplicate Files (SHA-256)"
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 12
                        font.weight: 600
                        color: "#E2E8F0"
                        wrapMode: Text.WordWrap
                    }
                    Text {
                        Layout.fillWidth: true
                        text: "Scans the creator folder by size + SHA-256 hash and removes exact duplicate copies safely."
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 10
                        color: "#94A3B8"
                        wrapMode: Text.WordWrap
                    }
                }
            }
        }
    }

    // Section 2: Timestamps, Audio Tags, Sidecars
    Rectangle {
        Layout.fillWidth: true
        implicitHeight: metaCol.implicitHeight + 20
        radius: 8
        color: "#121726"
        border.color: "#1E2638"
        border.width: 1

        ColumnLayout {
            id: metaCol
            anchors.fill: parent
            anchors.margins: 10
            spacing: 10

            Text {
                text: "METADATA & TIMESTAMPS (OFFLINE)"
                font.family: "Segoe UI, sans-serif"
                font.pixelSize: 11
                font.weight: 700
                color: "#38BDF8"
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                StyledSwitch {
                    objectName: "layoutMtimeSwitch"
                    checked: tabRoot.modal.optSetFileMtime
                    accentColor: "#38BDF8"
                    onToggled: function(val) { tabRoot.modal.optSetFileMtime = val }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 1
                    Text {
                        Layout.fillWidth: true
                        text: "Set File Modified Date to Post Date"
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 12
                        font.weight: 600
                        color: "#E2E8F0"
                        wrapMode: Text.WordWrap
                    }
                    Text {
                        Layout.fillWidth: true
                        text: "Updates OS file timestamps to match each post's publish date (helpful for Immich / Plex / Explorer)."
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 10
                        color: "#94A3B8"
                        wrapMode: Text.WordWrap
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                StyledSwitch {
                    objectName: "layoutAudioMetaSwitch"
                    checked: tabRoot.modal.optWriteAudioMetadata
                    accentColor: "#38BDF8"
                    onToggled: function(val) { tabRoot.modal.optWriteAudioMetadata = val }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 1
                    Text {
                        Layout.fillWidth: true
                        text: "Write Audio Metadata Tags"
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 12
                        font.weight: 600
                        color: "#E2E8F0"
                        wrapMode: Text.WordWrap
                    }
                    Text {
                        Layout.fillWidth: true
                        text: "Embeds creator, post title, album, and date tags into local MP3/FLAC/M4A/OGG/WAV files."
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 10
                        color: "#94A3B8"
                        wrapMode: Text.WordWrap
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                StyledSwitch {
                    objectName: "layoutWriteSidecarsSwitch"
                    checked: tabRoot.modal.optWriteSidecars
                    accentColor: "#38BDF8"
                    onToggled: function(val) { tabRoot.modal.optWriteSidecars = val }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 1
                    Text {
                        Layout.fillWidth: true
                        text: "Write Metadata Sidecars (.json / .txt)"
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 12
                        font.weight: 600
                        color: "#E2E8F0"
                        wrapMode: Text.WordWrap
                    }
                    Text {
                        Layout.fillWidth: true
                        text: "Generates companion sidecar files from local post metadata for Hydrus, Eagle, and gallery managers."
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 10
                        color: "#94A3B8"
                        wrapMode: Text.WordWrap
                    }
                }
            }

            GridLayout {
                Layout.fillWidth: true
                visible: tabRoot.modal.optWriteSidecars
                columns: tabRoot.isNarrow ? 1 : 2
                columnSpacing: 10
                rowSpacing: 8

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    Text { text: "Sidecar Format"; font.pixelSize: 11; color: "#CBD5E1" }
                    StyledComboBox {
                        objectName: "layoutSidecarFormatCombo"
                        Layout.fillWidth: true
                        value: tabRoot.modal.optSidecarFormat
                        model: [
                            { text: "JSON (.json)", value: "json" },
                            { text: "Tag Text (.txt)", value: "txt" },
                            { text: "Both (.json + .txt)", value: "both" }
                        ]
                        onValuePicked: function(val) { tabRoot.modal.optSidecarFormat = String(val) }
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    Text { text: "Sidecar Scope"; font.pixelSize: 11; color: "#CBD5E1" }
                    StyledComboBox {
                        objectName: "layoutSidecarScopeCombo"
                        Layout.fillWidth: true
                        value: tabRoot.modal.optSidecarScope
                        model: [
                            { text: "Per File", value: "per_file" },
                            { text: "Per Post Folder", value: "per_post" }
                        ]
                        onValuePicked: function(val) { tabRoot.modal.optSidecarScope = String(val) }
                    }
                }
            }
        }
    }
}
