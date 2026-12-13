import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Compact badge strip rendered on Watchlist creator cards for fallback sources, social links & actors.
Flow {
    id: badgeRow
    required property var view
    property var secondarySources: []
    property var socialLinks: []
    property var actors: []

    readonly property bool hasAny: (secondarySources && secondarySources.length > 0)
        || (socialLinks && socialLinks.length > 0)
        || (actors && actors.length > 0)

    visible: hasAny
    Layout.fillWidth: true
    spacing: 5

    // Secondary fallback sources pill
    Rectangle {
        visible: badgeRow.secondarySources && badgeRow.secondarySources.length > 0
        height: 19
        implicitWidth: secSrcTxt.implicitWidth + 12
        radius: 9
        color: "#0C2135"
        border.color: "#0284C7"
        border.width: 1

        Text {
            id: secSrcTxt
            anchors.centerIn: parent
            text: "🔗 +" + (badgeRow.secondarySources ? badgeRow.secondarySources.length : 0) + ((badgeRow.secondarySources && badgeRow.secondarySources.length === 1) ? " fallback source" : " fallback sources")
            font.family: "Segoe UI, sans-serif"
            font.pixelSize: 9
            font.weight: 600
            color: "#7DD3FC"
        }
    }

    // Clickable Social Link chips (X, Instagram, TikTok, etc.)
    Repeater {
        model: badgeRow.socialLinks || []
        Rectangle {
            height: 19
            implicitWidth: socTxt.implicitWidth + 12
            radius: 9
            color: socMouse.containsMouse ? "#251C42" : "#18132B"
            border.color: socMouse.containsMouse ? "#A78BFA" : "#5B21B6"
            border.width: 1

            Text {
                id: socTxt
                anchors.centerIn: parent
                text: (modelData.icon || "🌐") + " " + (modelData.label || "Link")
                font.family: "Segoe UI, sans-serif"
                font.pixelSize: 9
                font.weight: 600
                color: "#DDD6FE"
            }

            MouseArea {
                id: socMouse
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                ToolTip.visible: containsMouse
                ToolTip.delay: 250
                ToolTip.text: modelData.url || ""
                onClicked: if (modelData.url) Qt.openUrlExternally(modelData.url)
            }
        }
    }

    // Clickable Actor chips (filters Watchlist to that actor)
    Repeater {
        model: badgeRow.actors || []
        Rectangle {
            height: 19
            implicitWidth: actTxt.implicitWidth + 12
            radius: 9
            color: actMouse.containsMouse ? "#3B1339" : "#240F26"
            border.color: actMouse.containsMouse ? "#F472B6" : "#9D174D"
            border.width: 1

            Text {
                id: actTxt
                anchors.centerIn: parent
                text: "🎭 " + modelData
                font.family: "Segoe UI, sans-serif"
                font.pixelSize: 9
                font.weight: 600
                color: "#FBCFE8"
            }

            MouseArea {
                id: actMouse
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                ToolTip.visible: containsMouse
                ToolTip.delay: 250
                ToolTip.text: "Filter Watchlist to creators featuring " + modelData
                onClicked: {
                    if (badgeRow.view && badgeRow.view.bridge && badgeRow.view.bridge.watchlistModel) {
                        badgeRow.view.bridge.watchlistModel.setActorFilter(String(modelData || ""))
                    }
                }
            }
        }
    }
}
