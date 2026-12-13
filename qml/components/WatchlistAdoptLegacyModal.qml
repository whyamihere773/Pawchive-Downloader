import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "."

// Animated modal to adopt & standardize pre-existing downloads (OF-DL, manual saves, *source.mp4, UUIDs)
// into a Watchlist creator's Pawchive folder and archive DB (Issue #58-3).
Item {
    id: adoptRoot
    anchors.fill: parent
    visible: false
    z: 105
    focus: visible

    property var bridge: null
    property string targetUserId: ""
    property string targetService: ""
    property string creatorName: ""
    property string sourceDir: ""
    property bool moveFiles: false
    property bool isRunning: false
    property string statusLine: ""
    property string errorMsg: ""
    property var lastResult: null

    signal adoptCompleted(string summary)

    function open(uid, svc, cname) {
        targetUserId = String(uid || "")
        targetService = String(svc || "")
        creatorName = String(cname || uid || "Creator")
        sourceDir = ""
        srcFolderField.text = ""
        moveFiles = false
        isRunning = false
        statusLine = ""
        errorMsg = ""
        lastResult = null
        visible = true
    }

    function close() {
        if (isRunning && bridge) bridge.cancelAdoptLegacyDownloads()
        visible = false
    }

    function runScan(dryRun) {
        if (!bridge || isRunning) return
        var dir = srcFolderField.text.trim()
        if (!dir) {
            errorMsg = "Choose a folder of pre-existing downloads first."
            return
        }
        sourceDir = dir
        errorMsg = ""
        isRunning = true
        statusLine = dryRun ? "Scanning & matching files (dry run)..." : "Adopting & standardizing files..."
        bridge.runAdoptLegacyDownloads(targetUserId, targetService, dir, moveFiles, dryRun)
    }

    Connections {
        target: adoptRoot.bridge
        ignoreUnknownSignals: true
        function onLegacyAdoptProgress(msg) {
            if (adoptRoot.visible) adoptRoot.statusLine = msg
        }
        function onLegacyAdoptFinished(res) {
            if (!adoptRoot.visible) return
            adoptRoot.isRunning = false
            adoptRoot.lastResult = res || null
            if (!res || !res.ok) {
                adoptRoot.errorMsg = (res && res.error) ? res.error : "Adoption scan failed."
                return
            }
            if (res.dry_run) {
                adoptRoot.statusLine = "Preview ready: " + (res.matched_files || 0) + " matched across " + (res.matched_posts || 0) + " post(s) (" + (res.unmatched_files || 0) + " unmatched)."
            } else {
                var msg = "Adopted " + (res.adopted_files || 0) + " pre-existing file(s) into " + adoptRoot.creatorName + "'s library."
                adoptRoot.statusLine = msg
                adoptRoot.adoptCompleted(msg)
            }
        }
    }

    Rectangle {
        anchors.fill: parent
        color: "#CC060910"
        MouseArea { anchors.fill: parent; onClicked: if (!adoptRoot.isRunning) adoptRoot.close() }
    }

    Rectangle {
        id: dialogCard
        width: Math.min(parent.width - 48, 640)
        height: Math.min(parent.height - 48, contentCol.implicitHeight + 36)
        anchors.centerIn: parent
        radius: 14
        color: "#0E131D"
        border.color: "#26324A"
        border.width: 1.2
        scale: adoptRoot.visible ? 1.0 : 0.94
        Behavior on scale { SpringAnimation { spring: 4.5; damping: 0.35; mass: 0.85; epsilon: 0.005 } }

        MouseArea { anchors.fill: parent }

        ColumnLayout {
            id: contentCol
            anchors.fill: parent
            anchors.margins: 18
            spacing: 12

            // Header
            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Text { text: "📥"; font.pixelSize: 16 }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Text {
                        text: "Adopt Pre-Existing Downloads — " + adoptRoot.creatorName
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 14
                        font.weight: Font.Bold
                        color: "#F1F5F9"
                        elide: Text.ElideRight
                        Layout.fillWidth: true
                    }
                    Text {
                        text: "Matches existing files by UUID (xxxxx-0198990c-...), *source.mp4 stems, filenames, or post IDs — standardizes them into your library and skips re-downloading."
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 11
                        color: "#94A3B8"
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }
                }
            }

            Rectangle { Layout.fillWidth: true; height: 1; color: "#1E2638" }

            // Source Folder Picker
            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                StyledTextField {
                    id: srcFolderField
                    objectName: "legacyAdoptSourceField"
                    Layout.fillWidth: true
                    placeholderText: "Select folder containing files downloaded before Pawchive..."
                    enabled: !adoptRoot.isRunning
                }
                StyledButton {
                    text: "Browse"
                    iconText: "📁"
                    variant: "outline"
                    implicitHeight: 34
                    enabled: !adoptRoot.isRunning
                    onClicked: {
                        if (!adoptRoot.bridge) return
                        var d = adoptRoot.bridge.browseLegacyDownloadsFolder()
                        if (d) {
                            srcFolderField.text = d
                            adoptRoot.sourceDir = d
                        }
                    }
                }
            }

            // Copy vs Move option
            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                StyledSwitch {
                    id: moveModeSwitch
                    objectName: "legacyAdoptMoveSwitch"
                    label: adoptRoot.moveFiles ? "Move files into library (removes originals after verifying)" : "Copy files into library (safe — keeps original folder intact)"
                    checked: adoptRoot.moveFiles
                    enabled: !adoptRoot.isRunning
                    accentColor: "#F59E0B"
                    onToggled: function(v) { adoptRoot.moveFiles = v }
                }
            }

            // Live status & match breakdown
            Rectangle {
                visible: adoptRoot.statusLine.length > 0 || adoptRoot.lastResult !== null
                Layout.fillWidth: true
                implicitHeight: statusCol.implicitHeight + 16
                radius: 8
                color: "#111A2B"
                border.color: "#1E3A5F"
                border.width: 1

                ColumnLayout {
                    id: statusCol
                    anchors.fill: parent
                    anchors.margins: 8
                    spacing: 6

                    Text {
                        text: adoptRoot.statusLine
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 11
                        font.weight: 600
                        color: "#7DD3FC"
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }

                    Flow {
                        visible: adoptRoot.lastResult && adoptRoot.lastResult.ok
                        Layout.fillWidth: true
                        spacing: 8

                        Text {
                            text: "Scanned: " + ((adoptRoot.lastResult && adoptRoot.lastResult.total_scanned) || 0)
                            font.pixelSize: 11; color: "#CBD5E1"
                        }
                        Text {
                            text: "• Matched: " + ((adoptRoot.lastResult && adoptRoot.lastResult.matched_files) || 0)
                            font.pixelSize: 11; font.weight: Font.Bold; color: "#34D399"
                        }
                        Text {
                            text: "• Posts: " + ((adoptRoot.lastResult && adoptRoot.lastResult.matched_posts) || 0)
                            font.pixelSize: 11; color: "#A78BFA"
                        }
                        Text {
                            text: "• Unmatched: " + ((adoptRoot.lastResult && adoptRoot.lastResult.unmatched_files) || 0)
                            font.pixelSize: 11; color: "#94A3B8"
                        }
                    }

                    // Preview sample list
                    SmoothListView {
                        visible: adoptRoot.lastResult && adoptRoot.lastResult.sample_plan && adoptRoot.lastResult.sample_plan.length > 0
                        Layout.fillWidth: true
                        Layout.preferredHeight: Math.min(160, contentHeight)
                        model: (adoptRoot.lastResult && adoptRoot.lastResult.sample_plan) ? adoptRoot.lastResult.sample_plan : []
                        spacing: 3
                        delegate: Rectangle {
                            width: ListView.view.width
                            height: 24
                            radius: 4
                            color: "#0C1220"
                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: 8
                                anchors.rightMargin: 8
                                spacing: 6
                                Text {
                                    text: "[" + (modelData.reason || "match") + "]"
                                    font.family: "Consolas, monospace"
                                    font.pixelSize: 10
                                    color: "#38BDF8"
                                }
                                Text {
                                    text: String(modelData.src || "").split(/[\\/]/).pop() + "  →  " + String(modelData.dest || "").split(/[\\/]/).slice(-2).join("/")
                                    font.family: "Segoe UI, sans-serif"
                                    font.pixelSize: 10
                                    color: "#CBD5E1"
                                    elide: Text.ElideMiddle
                                    Layout.fillWidth: true
                                }
                            }
                        }
                    }
                }
            }

            Text {
                visible: adoptRoot.errorMsg.length > 0
                text: adoptRoot.errorMsg
                font.family: "Segoe UI, sans-serif"
                font.pixelSize: 11
                color: "#F87171"
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }

            // Footer buttons
            RowLayout {
                Layout.fillWidth: true
                spacing: 8

                StyledButton {
                    text: adoptRoot.isRunning ? "Cancel Scan" : "Close"
                    variant: "outline"
                    implicitHeight: 34
                    onClicked: adoptRoot.close()
                }

                Item { Layout.fillWidth: true }

                StyledButton {
                    objectName: "legacyAdoptPreviewBtn"
                    text: "Preview Matches"
                    iconText: "🔍"
                    variant: "outline"
                    implicitHeight: 34
                    enabled: !adoptRoot.isRunning
                    onClicked: adoptRoot.runScan(true)
                }

                StyledButton {
                    objectName: "legacyAdoptExecuteBtn"
                    text: adoptRoot.moveFiles ? "Move & Index Matched" : "Copy & Index Matched"
                    iconText: "📥"
                    variant: "primary"
                    implicitHeight: 34
                    enabled: !adoptRoot.isRunning && adoptRoot.lastResult && adoptRoot.lastResult.ok && (adoptRoot.lastResult.matched_files || 0) > 0
                    onClicked: adoptRoot.runScan(false)
                }
            }
        }
    }
}
