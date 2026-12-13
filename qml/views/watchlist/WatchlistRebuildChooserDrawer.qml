import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Inline Newtonian spring-animated 2-option chooser for per-creator Watchlist Rebuild:
// 1) Rebuild Local Layout (offline, applies current folder/naming settings to existing files)
// 2) Check Missing & Match Disk (online lookup, updates Archive/Browser badges & finds missing/incomplete posts)
Item {
    id: chooserDrawer
    required property var card
    required property var view

    readonly property bool isOpen: card.isRebuildChooserOpen && !card.isArtistRebuilding && !view.isRebuilding

    width: parent.width
    height: isOpen ? (drawerBg.implicitHeight + 4) : 0
    opacity: isOpen ? 1.0 : 0.0
    visible: height > 1
    clip: true

    Behavior on height {
        SpringAnimation {
            spring: 3.8
            damping: 0.38
            mass: 0.9
            epsilon: 0.5
        }
    }
    Behavior on opacity {
        NumberAnimation { duration: 140; easing.type: Easing.OutCubic }
    }

    function closeChooser() {
        var copy = Object.assign({}, chooserDrawer.view.expandedRebuildChoosers)
        delete copy[chooserDrawer.card.artistKey]
        chooserDrawer.view.expandedRebuildChoosers = copy
    }

    Rectangle {
        id: drawerBg
        width: parent.width
        y: 2
        implicitHeight: drawerCol.implicitHeight + 18
        radius: 8
        color: "#091A18"
        border.color: "#0F766E"
        border.width: 1

        Column {
            id: drawerCol
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: 9
            spacing: 7

            RowLayout {
                width: parent.width
                spacing: 6

                Text {
                    text: "🗂️"
                    font.pixelSize: 11
                    Layout.alignment: Qt.AlignVCenter
                }

                Text {
                    Layout.fillWidth: true
                    text: chooserDrawer.view.tr(
                        "watchlist_rebuild_choose_title",
                        "Choose rebuild mode for this creator:"
                    )
                    font.family: "Segoe UI, Inter, sans-serif"
                    font.pixelSize: 11
                    font.weight: 600
                    color: "#99F6E4"
                    wrapMode: Text.WordWrap
                }

                Rectangle {
                    width: 22
                    height: 22
                    radius: 5
                    color: closeMouse.containsMouse ? "#13332F" : "transparent"
                    border.color: closeMouse.containsMouse ? "#14B8A6" : "transparent"
                    border.width: 1
                    Behavior on color { ColorAnimation { duration: 110 } }

                    Text {
                        anchors.centerIn: parent
                        text: "✕"
                        font.pixelSize: 10
                        color: closeMouse.containsMouse ? "#CCFBF1" : "#5EEAD4"
                    }

                    MouseArea {
                        id: closeMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: chooserDrawer.closeChooser()
                    }
                }
            }

            Flow {
                id: chooserFlow
                width: parent.width
                spacing: 8

                // Option 1: Rebuild Local Layout (offline — apply current folder/naming settings)
                Rectangle {
                    objectName: "watchlistReorganizeLayoutBtn"
                    height: 30
                    implicitWidth: layoutRow.implicitWidth + 20
                    width: chooserFlow.width > 0 ? Math.min(implicitWidth, chooserFlow.width) : implicitWidth
                    clip: true
                    radius: 6
                    color: layoutMouse.pressed ? "#062A24" : (layoutMouse.containsMouse ? "#0D3D35" : "#082923")
                    border.color: layoutMouse.containsMouse ? "#34D399" : "#10B981"
                    border.width: 1.1
                    Behavior on color { ColorAnimation { duration: 110 } }
                    Behavior on border.color { ColorAnimation { duration: 110 } }
                    scale: layoutMouse.pressed ? 0.94 : (layoutMouse.containsMouse ? 1.03 : 1.0)
                    transformOrigin: Item.Center
                    Behavior on scale {
                        SpringAnimation { spring: 4.5; damping: 0.35; mass: 0.8; epsilon: 0.005 }
                    }

                    Row {
                        id: layoutRow
                        anchors.centerIn: parent
                        spacing: 5
                        Text {
                            text: "🗂️"
                            font.pixelSize: 10
                            anchors.verticalCenter: parent.verticalCenter
                        }
                        Text {
                            text: chooserDrawer.view.tr("watchlist_rebuild_layout_btn", "Rebuild Local Layout")
                            font.family: "Segoe UI, sans-serif"
                            font.pixelSize: 11
                            font.weight: Font.Bold
                            color: "#A7F3D0"
                            elide: Text.ElideRight
                            maximumLineCount: 1
                            width: Math.min(implicitWidth, chooserFlow.width - 38)
                            anchors.verticalCenter: parent.verticalCenter
                        }
                    }

                    MouseArea {
                        id: layoutMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        ToolTip.visible: containsMouse
                        ToolTip.delay: 220
                        ToolTip.text: chooserDrawer.view.tr(
                            "watchlist_rebuild_layout_tip",
                            "Pick folder and naming settings (Subfolder Per Post, Date Folders, Group by File Type, Filename Style) and reorganize existing files on disk — instant & offline"
                        )
                        onClicked: {
                            chooserDrawer.closeChooser()
                            chooserDrawer.view.openLayoutRebuildModalForCreator(
                                chooserDrawer.card.artistUserId,
                                chooserDrawer.card.artistService,
                                chooserDrawer.card.artistCreatorName || chooserDrawer.card.artistUserId
                            )
                        }
                    }
                }

                // Option 2: Check Missing & Match Disk (online lookup)
                Rectangle {
                    objectName: "watchlistCheckMissingBtn"
                    height: 30
                    implicitWidth: missingRow.implicitWidth + 20
                    width: chooserFlow.width > 0 ? Math.min(implicitWidth, chooserFlow.width) : implicitWidth
                    clip: true
                    radius: 6
                    color: missingMouse.pressed ? "#0A2533" : (missingMouse.containsMouse ? "#0E3447" : "#09212E")
                    border.color: missingMouse.containsMouse ? "#38BDF8" : "#0284C7"
                    border.width: 1.1
                    Behavior on color { ColorAnimation { duration: 110 } }
                    Behavior on border.color { ColorAnimation { duration: 110 } }
                    scale: missingMouse.pressed ? 0.94 : (missingMouse.containsMouse ? 1.03 : 1.0)
                    transformOrigin: Item.Center
                    Behavior on scale {
                        SpringAnimation { spring: 4.5; damping: 0.35; mass: 0.8; epsilon: 0.005 }
                    }

                    Row {
                        id: missingRow
                        anchors.centerIn: parent
                        spacing: 5
                        Text {
                            text: "🔍"
                            font.pixelSize: 10
                            anchors.verticalCenter: parent.verticalCenter
                        }
                        Text {
                            text: chooserDrawer.view.tr("watchlist_check_missing_btn", "Check Missing & Match Disk")
                            font.family: "Segoe UI, sans-serif"
                            font.pixelSize: 11
                            font.weight: Font.Bold
                            color: "#BAE6FD"
                            elide: Text.ElideRight
                            maximumLineCount: 1
                            width: Math.min(implicitWidth, chooserFlow.width - 38)
                            anchors.verticalCenter: parent.verticalCenter
                        }
                    }

                    MouseArea {
                        id: missingMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        ToolTip.visible: containsMouse
                        ToolTip.delay: 220
                        ToolTip.text: chooserDrawer.view.tr(
                            "watchlist_check_missing_tip",
                            "Scan disk files against online posts, refresh Archive & Browser on-disk indicators, and find missing or incomplete posts to download"
                        )
                        onClicked: {
                            chooserDrawer.closeChooser()
                            if (chooserDrawer.view.bridge) {
                                chooserDrawer.view.bridge.rebuildWatchlistArtist(
                                    chooserDrawer.card.artistUserId,
                                    chooserDrawer.card.artistService
                                )
                            }
                        }
                    }
                }

                // Option 3: Adopt Pre-Existing Downloads (standardize & skip re-downloading)
                Rectangle {
                    objectName: "watchlistAdoptLegacyBtn"
                    height: 30
                    implicitWidth: adoptRow.implicitWidth + 20
                    width: chooserFlow.width > 0 ? Math.min(implicitWidth, chooserFlow.width) : implicitWidth
                    clip: true
                    radius: 6
                    color: adoptMouse.pressed ? "#221608" : (adoptMouse.containsMouse ? "#33220C" : "#1C1408")
                    border.color: adoptMouse.containsMouse ? "#FBBF24" : "#B45309"
                    border.width: 1.1
                    Behavior on color { ColorAnimation { duration: 110 } }
                    Behavior on border.color { ColorAnimation { duration: 110 } }
                    scale: adoptMouse.pressed ? 0.94 : (adoptMouse.containsMouse ? 1.03 : 1.0)
                    transformOrigin: Item.Center
                    Behavior on scale {
                        SpringAnimation { spring: 4.5; damping: 0.35; mass: 0.8; epsilon: 0.005 }
                    }

                    Row {
                        id: adoptRow
                        anchors.centerIn: parent
                        spacing: 5
                        Text { text: "📥"; font.pixelSize: 10; anchors.verticalCenter: parent.verticalCenter }
                        Text {
                            text: chooserDrawer.view.tr("watchlist_adopt_legacy_btn", "Adopt Existing Downloads...")
                            font.family: "Segoe UI, sans-serif"
                            font.pixelSize: 11
                            font.weight: Font.Bold
                            color: "#FDE68A"
                            elide: Text.ElideRight
                            maximumLineCount: 1
                            width: Math.min(implicitWidth, chooserFlow.width - 38)
                            anchors.verticalCenter: parent.verticalCenter
                        }
                    }

                    MouseArea {
                        id: adoptMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        ToolTip.visible: containsMouse
                        ToolTip.delay: 220
                        ToolTip.text: chooserDrawer.view.tr(
                            "watchlist_adopt_legacy_tip",
                            "Scan a folder of files downloaded before Pawchive (UUIDs, *source.mp4, post IDs), standardize them into this creator's library, and skip re-downloading"
                        )
                        onClicked: {
                            chooserDrawer.closeChooser()
                            chooserDrawer.view.openAdoptLegacyModal(
                                chooserDrawer.card.artistUserId,
                                chooserDrawer.card.artistService,
                                chooserDrawer.card.artistCreatorName || chooserDrawer.card.artistUserId
                            )
                        }
                    }
                }
            }
        }
    }
}
