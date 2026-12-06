import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Inline Newtonian spring-animated breakdown & action picker for Watchlist Rebuild gaps
Item {
    id: gapsDrawer
    required property var card
    required property var view

    readonly property var summary: card.rebuildSummary
    readonly property bool hasGaps: !!(summary && summary.hasGaps)
    readonly property bool isOpen: hasGaps && card.isRebuildMenuOpen
    readonly property int partialPosts: summary ? (summary.partialPosts || 0) : 0
    readonly property int missingPosts: summary ? (summary.missingPosts || 0) : 0
    readonly property int partialFiles: summary ? (summary.partialMissingFiles || 0) : 0
    readonly property int missingFiles: summary ? (summary.missingOnlyFiles || 0) : 0
    readonly property int totalPosts: partialPosts + missingPosts
    readonly property int totalFiles: summary ? (summary.totalMissingFiles || (partialFiles + missingFiles)) : 0

    width: parent.width
    height: isOpen ? (drawerBg.implicitHeight + 4) : 0
    opacity: isOpen ? 1.0 : 0.0
    visible: height > 1
    clip: true

    Behavior on height {
        SpringAnimation {
            spring: 3.6
            damping: 0.36
            mass: 0.9
            epsilon: 0.5
        }
    }
    Behavior on opacity {
        NumberAnimation { duration: 150; easing.type: Easing.OutCubic }
    }

    Rectangle {
        id: drawerBg
        width: parent.width
        y: 2
        implicitHeight: drawerCol.implicitHeight + 20
        radius: 8
        color: "#161207"
        border.color: "#B45309"
        border.width: 1

        Column {
            id: drawerCol
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: 10
            spacing: 8

            // Header row: breakdown summary + dismiss button
            RowLayout {
                width: parent.width
                spacing: 8

                Text {
                    text: "⚠️"
                    font.pixelSize: 12
                    Layout.alignment: Qt.AlignVCenter
                }

                Text {
                    Layout.fillWidth: true
                    text: {
                        var parts = []
                        if (gapsDrawer.partialPosts > 0) {
                            parts.push(
                                gapsDrawer.partialPosts + " incomplete/mismatched "
                                + (gapsDrawer.partialPosts === 1 ? "post" : "posts")
                                + " (" + gapsDrawer.partialFiles + " "
                                + (gapsDrawer.partialFiles === 1 ? "file" : "files") + ")"
                            )
                        }
                        if (gapsDrawer.missingPosts > 0) {
                            parts.push(
                                gapsDrawer.missingPosts + " completely missing "
                                + (gapsDrawer.missingPosts === 1 ? "post" : "posts")
                                + " (" + gapsDrawer.missingFiles + " "
                                + (gapsDrawer.missingFiles === 1 ? "file" : "files") + ")"
                            )
                        }
                        return "Rebuild found: " + parts.join("  •  ")
                    }
                    font.family: "Segoe UI, Inter, sans-serif"
                    font.pixelSize: 11
                    font.weight: 600
                    color: "#FDE68A"
                    wrapMode: Text.WordWrap
                }

                // Dismiss button
                Rectangle {
                    width: 22
                    height: 22
                    radius: 5
                    color: dismissMouse.containsMouse ? "#2D1E0A" : "transparent"
                    border.color: dismissMouse.containsMouse ? "#D97706" : "transparent"
                    border.width: 1
                    Behavior on color { ColorAnimation { duration: 110 } }

                    Text {
                        anchors.centerIn: parent
                        text: "✕"
                        font.pixelSize: 10
                        color: dismissMouse.containsMouse ? "#FEF08A" : "#A16207"
                    }

                    MouseArea {
                        id: dismissMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        ToolTip.visible: containsMouse
                        ToolTip.delay: 250
                        ToolTip.text: gapsDrawer.view.tr("watchlist_rebuild_dismiss_tip", "Dismiss rebuild gap notice for this creator")
                        onClicked: {
                            if (gapsDrawer.view.bridge) {
                                gapsDrawer.view.bridge.dismissWatchlistRebuildGaps(gapsDrawer.card.artistUserId, gapsDrawer.card.artistService)
                            }
                        }
                    }
                }
            }

            // Action choices: Both / Only Incomplete / Only Completely Missing
            Flow {
                id: gapsFlow
                width: parent.width
                spacing: 8

                // 1) Download Both (Missing + Incomplete) — shown when both buckets have posts
                Rectangle {
                    objectName: "watchlistRebuildDownloadBothBtn"
                    visible: gapsDrawer.partialPosts > 0 && gapsDrawer.missingPosts > 0
                    height: 28
                    implicitWidth: bothRow.implicitWidth + 20
                    width: Math.min(implicitWidth, gapsFlow.width)
                    radius: 6
                    color: bothMouse.pressed ? "#3B2406" : (bothMouse.containsMouse ? "#452A08" : "#2D1C06")
                    border.color: bothMouse.containsMouse ? "#FBBF24" : "#D97706"
                    border.width: 1.2
                    Behavior on color { ColorAnimation { duration: 110 } }
                    Behavior on border.color { ColorAnimation { duration: 110 } }
                    scale: bothMouse.pressed ? 0.94 : (bothMouse.containsMouse ? 1.035 : 1.0)
                    transformOrigin: Item.Center
                    Behavior on scale {
                        SpringAnimation { spring: 4.5; damping: 0.35; mass: 0.8; epsilon: 0.005 }
                    }

                    Row {
                        id: bothRow
                        anchors.centerIn: parent
                        spacing: 5
                        Text {
                            text: "↓"
                            font.pixelSize: 12
                            font.weight: Font.Bold
                            color: "#FBBF24"
                            anchors.verticalCenter: parent.verticalCenter
                        }
                        Text {
                            text: "Download Both (" + gapsDrawer.totalPosts + " posts · " + gapsDrawer.totalFiles + " files)"
                            font.family: "Segoe UI, sans-serif"
                            font.pixelSize: 11
                            font.weight: Font.Bold
                            color: "#FEF3C7"
                            anchors.verticalCenter: parent.verticalCenter
                        }
                    }

                    MouseArea {
                        id: bothMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        ToolTip.visible: containsMouse
                        ToolTip.delay: 250
                        ToolTip.text: "Download all missing files from incomplete posts AND all completely missing posts"
                        onClicked: {
                            if (gapsDrawer.view.bridge) {
                                gapsDrawer.view.bridge.downloadWatchlistRebuildGaps(gapsDrawer.card.artistUserId, gapsDrawer.card.artistService, "both")
                            }
                        }
                    }
                }

                // 2) Only Incomplete / Mismatched Posts
                Rectangle {
                    objectName: "watchlistRebuildDownloadPartialBtn"
                    visible: gapsDrawer.partialPosts > 0
                    height: 28
                    implicitWidth: partialRow.implicitWidth + 20
                    width: Math.min(implicitWidth, gapsFlow.width)
                    radius: 6
                    color: partialMouse.pressed ? "#2B1B07" : (partialMouse.containsMouse ? "#38240A" : "#211607")
                    border.color: partialMouse.containsMouse ? "#F59E0B" : "#92400E"
                    border.width: 1
                    Behavior on color { ColorAnimation { duration: 110 } }
                    Behavior on border.color { ColorAnimation { duration: 110 } }
                    scale: partialMouse.pressed ? 0.94 : (partialMouse.containsMouse ? 1.035 : 1.0)
                    transformOrigin: Item.Center
                    Behavior on scale {
                        SpringAnimation { spring: 4.5; damping: 0.35; mass: 0.8; epsilon: 0.005 }
                    }

                    Row {
                        id: partialRow
                        anchors.centerIn: parent
                        spacing: 5
                        Text {
                            text: "🔧"
                            font.pixelSize: 10
                            anchors.verticalCenter: parent.verticalCenter
                        }
                        Text {
                            text: "Only Incomplete / Mismatched (" + gapsDrawer.partialPosts + " · " + gapsDrawer.partialFiles + " files)"
                            font.family: "Segoe UI, sans-serif"
                            font.pixelSize: 11
                            font.weight: 600
                            color: "#FCD34D"
                            anchors.verticalCenter: parent.verticalCenter
                        }
                    }

                    MouseArea {
                        id: partialMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        ToolTip.visible: containsMouse
                        ToolTip.delay: 250
                        ToolTip.text: "Download only the missing or mismatched files inside posts that already exist on disk"
                        onClicked: {
                            if (gapsDrawer.view.bridge) {
                                gapsDrawer.view.bridge.downloadWatchlistRebuildGaps(gapsDrawer.card.artistUserId, gapsDrawer.card.artistService, "partial")
                            }
                        }
                    }
                }

                // 3) Only Completely Missing Posts
                Rectangle {
                    objectName: "watchlistRebuildDownloadMissingBtn"
                    visible: gapsDrawer.missingPosts > 0
                    height: 28
                    implicitWidth: missingRow.implicitWidth + 20
                    width: Math.min(implicitWidth, gapsFlow.width)
                    radius: 6
                    color: missingMouse.pressed ? "#0C2936" : (missingMouse.containsMouse ? "#113747" : "#0B222D")
                    border.color: missingMouse.containsMouse ? "#38BDF8" : "#0369A1"
                    border.width: 1
                    Behavior on color { ColorAnimation { duration: 110 } }
                    Behavior on border.color { ColorAnimation { duration: 110 } }
                    scale: missingMouse.pressed ? 0.94 : (missingMouse.containsMouse ? 1.035 : 1.0)
                    transformOrigin: Item.Center
                    Behavior on scale {
                        SpringAnimation { spring: 4.5; damping: 0.35; mass: 0.8; epsilon: 0.005 }
                    }

                    Row {
                        id: missingRow
                        anchors.centerIn: parent
                        spacing: 5
                        Text {
                            text: "📥"
                            font.pixelSize: 10
                            anchors.verticalCenter: parent.verticalCenter
                        }
                        Text {
                            text: "Only Completely Missing (" + gapsDrawer.missingPosts + " · " + gapsDrawer.missingFiles + " files)"
                            font.family: "Segoe UI, sans-serif"
                            font.pixelSize: 11
                            font.weight: 600
                            color: "#BAE6FD"
                            anchors.verticalCenter: parent.verticalCenter
                        }
                    }

                    MouseArea {
                        id: missingMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        ToolTip.visible: containsMouse
                        ToolTip.delay: 250
                        ToolTip.text: "Download only posts that have 0 files on disk"
                        onClicked: {
                            if (gapsDrawer.view.bridge) {
                                gapsDrawer.view.bridge.downloadWatchlistRebuildGaps(gapsDrawer.card.artistUserId, gapsDrawer.card.artistService, "missing")
                            }
                        }
                    }
                }
            }
        }
    }
}
