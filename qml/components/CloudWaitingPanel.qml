import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Cloud links waiting for a free-tier quota to reset (kept across restarts, resumed automatically).
// Collapsible; springs open/closed like the rest of the app.
Rectangle {
    id: waitRoot
    property var bridge: null
    property var trFn: null
    property bool expanded: true
    readonly property int count: bridge ? bridge.cloudWaitingCount : 0
    readonly property var rows: bridge ? bridge.cloudWaitingJobs : []
    readonly property int rowHeight: 46
    readonly property int listHeight: Math.min(rows.length, 4) * (rowHeight + 4)

    function tr(key, fallback) { return trFn ? trFn(key, fallback) : fallback }

    Layout.fillWidth: true
    Layout.preferredHeight: count > 0 ? header.height + 16 + (expanded ? listHeight + 6 : 0) : 0
    visible: Layout.preferredHeight > 0.5
    opacity: count > 0 ? 1 : 0
    radius: 6
    color: "#0B0E14"
    border.color: "#3B2F12"
    border.width: 1
    clip: true

    Behavior on Layout.preferredHeight {
        SpringAnimation { spring: 4.2; damping: 0.32; mass: 0.9; epsilon: 0.25 }
    }
    Behavior on opacity { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }

    // "in 2 h 05 min" texts are recomputed while the panel is on screen
    Timer {
        interval: 30000
        repeat: true
        running: waitRoot.visible && waitRoot.count > 0
        onTriggered: if (waitRoot.bridge) waitRoot.bridge.refreshCloudWaiting()
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 8
        spacing: 6

        RowLayout {
            id: header
            Layout.fillWidth: true
            spacing: 8

            Text { text: "⏳"; font.pixelSize: 13 }
            Text {
                Layout.fillWidth: true
                text: waitRoot.tr("cloud_waiting_title", "Waiting for quota") + " (" + waitRoot.count + ") — "
                      + waitRoot.tr("cloud_waiting_hint", "these resume by themselves when the host's limit resets, even after a restart")
                font.family: "Segoe UI, sans-serif"
                font.pixelSize: 12
                color: "#FBBF24"
                elide: Text.ElideRight
            }
            StyledButton {
                text: waitRoot.tr("btn_clear_all", "Clear All")
                height: 26
                onClicked: if (waitRoot.bridge) waitRoot.bridge.clearCloudWaitingJobs()
            }
            Rectangle {
                width: 26; height: 26; radius: 5
                color: chevMouse.containsMouse ? "#1F283B" : "transparent"
                Behavior on color { ColorAnimation { duration: 100 } }
                Text {
                    anchors.centerIn: parent
                    text: "▾"
                    color: "#94A3B8"
                    font.pixelSize: 13
                    rotation: waitRoot.expanded ? 0 : -90
                    Behavior on rotation { SpringAnimation { spring: 5; damping: 0.35 } }
                }
                MouseArea {
                    id: chevMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: waitRoot.expanded = !waitRoot.expanded
                }
            }
        }

        ListView {
            id: waitList
            Layout.fillWidth: true
            Layout.preferredHeight: waitRoot.expanded ? waitRoot.listHeight : 0
            clip: true
            spacing: 4
            model: waitRoot.rows
            boundsBehavior: Flickable.StopAtBounds
            reuseItems: true

            add: Transition { NumberAnimation { property: "opacity"; from: 0; to: 1; duration: 160 } }

            delegate: Rectangle {
                required property var modelData
                width: waitList.width
                height: waitRoot.rowHeight
                radius: 6
                color: rowMouse.containsMouse ? "#111622" : "#0E121A"
                Behavior on color { ColorAnimation { duration: 100 } }

                MouseArea { id: rowMouse; anchors.fill: parent; hoverEnabled: true; acceptedButtons: Qt.NoButton }

                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 10
                    anchors.rightMargin: 8
                    spacing: 10

                    Text {
                        text: (modelData.platform || "cloud").toUpperCase()
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 10
                        font.weight: 600
                        color: "#FCD34D"
                        Layout.preferredWidth: 78
                        elide: Text.ElideRight
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 1
                        Text {
                            Layout.fillWidth: true
                            text: modelData.title || modelData.url
                            font.family: "Segoe UI, sans-serif"
                            font.pixelSize: 12
                            color: "#E2E8F0"
                            elide: Text.ElideMiddle
                        }
                        Text {
                            Layout.fillWidth: true
                            text: modelData.waitText + " · " + modelData.reason
                            font.family: "Segoe UI, sans-serif"
                            font.pixelSize: 10
                            color: "#94A3B8"
                            elide: Text.ElideRight
                        }
                    }
                    StyledButton {
                        text: waitRoot.tr("btn_try_now", "Try Now")
                        height: 26
                        onClicked: if (waitRoot.bridge) waitRoot.bridge.retryCloudJobNow(modelData.id)
                    }
                    StyledButton {
                        text: waitRoot.tr("btn_remove", "Remove")
                        height: 26
                        onClicked: if (waitRoot.bridge) waitRoot.bridge.removeCloudJob(modelData.id)
                    }
                }
            }
        }
    }
}
