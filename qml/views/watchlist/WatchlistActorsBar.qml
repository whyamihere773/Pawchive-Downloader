import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../../components"

// Collapsible Actor / Performer Directory Panel in Watchlist (Issue #58-4).
// Displays actors with custom portrait photos and cross-creator counts; clicking an actor
// filters the Watchlist to all creators featuring that actor.
Rectangle {
    id: actorsBar
    required property var view
    property bool expanded: false
    property var actorsData: []
    readonly property string activeActor: (view.bridge && view.bridge.watchlistModel) ? view.bridge.watchlistModel.actorFilter : ""

    Layout.fillWidth: true
    visible: expanded || activeActor.length > 0
    implicitHeight: visible ? (actorsCol.implicitHeight + 20) : 0
    radius: 10
    color: "#0E131E"
    border.color: activeActor.length > 0 ? "#DB2777" : "#1E2638"
    border.width: 1
    clip: true

    function reloadActors() {
        if (view && view.bridge && view.bridge.getActorsDirectory) {
            actorsData = view.bridge.getActorsDirectory() || []
        }
    }

    function _toImg(raw) {
        var s = String(raw || "").trim()
        if (!s) return ""
        if (s.indexOf("http://") === 0 || s.indexOf("https://") === 0 || s.indexOf("file://") === 0) return s
        return "file:///" + s.replace(/\\/g, "/")
    }

    Component.onCompleted: reloadActors()
    onExpandedChanged: if (expanded) reloadActors()

    Connections {
        target: actorsBar.view ? actorsBar.view.bridge : null
        ignoreUnknownSignals: true
        function onActorsChanged() { actorsBar.reloadActors() }
        function onWatchlistChanged() { if (actorsBar.expanded) actorsBar.reloadActors() }
    }

    ColumnLayout {
        id: actorsCol
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: 10
        spacing: 8

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            Text { text: "🎭"; font.pixelSize: 13 }
            Text {
                text: actorsBar.activeActor.length > 0
                    ? ("Filtering by Actor: " + actorsBar.activeActor)
                    : ("Actors Directory (" + (actorsBar.actorsData ? actorsBar.actorsData.length : 0) + ")")
                font.family: "Segoe UI, sans-serif"
                font.pixelSize: 12
                font.weight: Font.Bold
                color: actorsBar.activeActor.length > 0 ? "#F9A8D4" : "#E2E8F0"
                Layout.fillWidth: true
            }

            StyledTextField {
                id: quickActorField
                objectName: "quickAddActorField"
                visible: actorsBar.expanded
                Layout.preferredWidth: 180
                placeholderText: "New actor name..."
                onAccepted: quickAddActorBtn.clicked()
            }

            StyledButton {
                id: quickAddActorBtn
                objectName: "quickAddActorBtn"
                visible: actorsBar.expanded
                text: "Add"
                iconText: "+"
                variant: "outline"
                implicitHeight: 30
                onClicked: {
                    var nm = quickActorField.text.trim()
                    if (!nm || !actorsBar.view.bridge) return
                    actorsBar.view.bridge.saveActorProfile(nm, "", "")
                    quickActorField.text = ""
                    actorsBar.reloadActors()
                }
            }

            StyledButton {
                visible: actorsBar.activeActor.length > 0
                text: "Clear Actor Filter"
                variant: "outline"
                implicitHeight: 28
                onClicked: {
                    if (actorsBar.view.bridge && actorsBar.view.bridge.watchlistModel) {
                        actorsBar.view.bridge.watchlistModel.setActorFilter("")
                    }
                }
            }
        }

        // Empty hint
        Text {
            visible: actorsBar.expanded && (!actorsBar.actorsData || actorsBar.actorsData.length === 0)
            text: "No actors added yet. Add actor names here or inside any creator's Settings -> Profile & Actors to group videos across creators."
            font.family: "Segoe UI, sans-serif"
            font.pixelSize: 11
            color: "#64748B"
            wrapMode: Text.WordWrap
            Layout.fillWidth: true
        }

        // Horizontal actor photo cards strip
        Flickable {
            visible: actorsBar.expanded && actorsBar.actorsData && actorsBar.actorsData.length > 0
            Layout.fillWidth: true
            Layout.preferredHeight: 84
            contentWidth: actorCardsRow.implicitWidth
            clip: true
            boundsBehavior: Flickable.StopAtBounds

            Row {
                id: actorCardsRow
                spacing: 8
                height: parent.height

                Repeater {
                    model: actorsBar.actorsData || []

                    Rectangle {
                        id: actorCard
                        readonly property bool isSelected: actorsBar.activeActor.toLowerCase() === String(modelData.name || "").toLowerCase()
                        width: Math.max(150, actorCardRow.implicitWidth + 20)
                        height: 76
                        radius: 10
                        color: isSelected ? "#2C122D" : (cardHover.containsMouse ? "#161D2F" : "#111726")
                        border.color: isSelected ? "#EC4899" : (cardHover.containsMouse ? "#475569" : "#1E293B")
                        border.width: isSelected ? 1.5 : 1
                        Behavior on color { ColorAnimation { duration: 120 } }
                        Behavior on border.color { ColorAnimation { duration: 120 } }

                        Row {
                            id: actorCardRow
                            anchors.verticalCenter: parent.verticalCenter
                            anchors.left: parent.left
                            anchors.leftMargin: 10
                            spacing: 10

                            // Clickable circular actor photo (click to set/change portrait)
                            Rectangle {
                                width: 52
                                height: 52
                                radius: 26
                                anchors.verticalCenter: parent.verticalCenter
                                color: "#1E1B3A"
                                border.color: isSelected ? "#F472B6" : "#334155"
                                border.width: 1.5
                                clip: true

                                Image {
                                    anchors.fill: parent
                                    source: actorsBar._toImg(modelData.photo_path)
                                    fillMode: Image.PreserveAspectCrop
                                    visible: status === Image.Ready
                                    asynchronous: true
                                }

                                Text {
                                    anchors.centerIn: parent
                                    visible: !modelData.photo_path
                                    text: String(modelData.name || "?").substring(0, 1).toUpperCase()
                                    font.family: "Segoe UI, sans-serif"
                                    font.pixelSize: 18
                                    font.weight: Font.Bold
                                    color: "#F9A8D4"
                                }

                                MouseArea {
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    ToolTip.visible: containsMouse
                                    ToolTip.delay: 250
                                    ToolTip.text: "Click to set/change portrait photo for " + (modelData.name || "actor")
                                    onClicked: {
                                        if (!actorsBar.view.bridge) return
                                        var img = actorsBar.view.bridge.browseProfileImageFile()
                                        if (img) {
                                            actorsBar.view.bridge.saveActorProfile(modelData.name, img, modelData.notes || "")
                                        }
                                    }
                                }
                            }

                            Column {
                                anchors.verticalCenter: parent.verticalCenter
                                spacing: 3

                                Text {
                                    text: modelData.name || "Actor"
                                    font.family: "Segoe UI, sans-serif"
                                    font.pixelSize: 12
                                    font.weight: Font.Bold
                                    color: isSelected ? "#FDF2F8" : "#F1F5F9"
                                }
                                Text {
                                    text: (modelData.creator_count || 0) + ((modelData.creator_count || 0) === 1 ? " creator" : " creators")
                                    font.family: "Segoe UI, sans-serif"
                                    font.pixelSize: 10
                                    color: isSelected ? "#F9A8D4" : "#94A3B8"
                                }
                                Text {
                                    text: isSelected ? "● Active filter" : "Click to filter"
                                    font.family: "Segoe UI, sans-serif"
                                    font.pixelSize: 9
                                    color: isSelected ? "#F472B6" : "#64748B"
                                }
                            }
                        }

                        MouseArea {
                            id: cardHover
                            anchors.fill: parent
                            anchors.leftMargin: 64
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (!actorsBar.view.bridge || !actorsBar.view.bridge.watchlistModel) return
                                if (actorCard.isSelected) {
                                    actorsBar.view.bridge.watchlistModel.setActorFilter("")
                                } else {
                                    actorsBar.view.bridge.watchlistModel.setActorFilter(modelData.name || "")
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
