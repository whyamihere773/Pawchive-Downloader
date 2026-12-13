import QtQuick
import QtQuick.Layouts

Rectangle {
    id: root

    property string title: ""
    property string iconText: ""
    property bool interactive: true
    property real entranceOffsetY: 0
    property real entranceOpacity: 1.0
    property color customBorderColor: "transparent"
    property int customBorderWidth: 0

    readonly property bool _reducedMotion: (typeof appBridge !== "undefined" && appBridge && (appBridge.reducedMotion || appBridge.disableAllAnimations))
        ? true : false
    readonly property bool _highContrast: (typeof appBridge !== "undefined" && appBridge && appBridge.highContrastMode !== undefined)
        ? appBridge.highContrastMode : false
    readonly property real _fontScale: (typeof appBridge !== "undefined" && appBridge && appBridge.fontScale !== undefined)
        ? appBridge.fontScale : 1.0

    default property alias content: contentContainer.data

    color: (cardHover.hovered && root.interactive)
        ? (_highContrast ? "#1E2534" : "#1B1F2A")
        : (_highContrast ? "#171C28" : "#181B22")
    border.color: (customBorderColor !== "transparent" && customBorderColor != "")
        ? customBorderColor
        : ((cardHover.hovered && root.interactive)
            ? (_highContrast ? "#60A5FA" : "#38BDF8")
            : (_highContrast ? "#52627A" : "#282E3D"))
    border.width: (customBorderWidth > 0) ? customBorderWidth : (_highContrast ? 1.5 : 1)
    radius: 10
    opacity: _reducedMotion ? 1.0 : root.entranceOpacity

    width: parent ? parent.width : implicitWidth
    implicitHeight: mainCol.implicitHeight + 28
    implicitWidth: 0
    Layout.fillWidth: true
    Layout.minimumWidth: 0

    HoverHandler {
        id: cardHover
        enabled: root.interactive
    }

    transform: Translate {
        y: root._reducedMotion ? 0.0 : (((cardHover.hovered && root.interactive) ? -2.0 : 0.0) + root.entranceOffsetY)
        Behavior on y {
            enabled: !root._reducedMotion
            SpringAnimation {
                spring: 4.0
                damping: 0.38
                mass: 1.0
                epsilon: 0.25
            }
        }
    }

    Behavior on border.color {
        ColorAnimation { duration: root._reducedMotion ? 0 : 180; easing.type: Easing.OutCubic }
    }
    Behavior on color {
        ColorAnimation { duration: root._reducedMotion ? 0 : 180; easing.type: Easing.OutCubic }
    }
    Behavior on opacity {
        NumberAnimation { duration: root._reducedMotion ? 0 : 240; easing.type: Easing.OutCubic }
    }

    ColumnLayout {
        id: mainCol
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: 14
        spacing: 12

        // Header
        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            visible: root.title.length > 0

            Text {
                text: root.iconText
                visible: root.iconText.length > 0
                font.pixelSize: Math.round(14 * root._fontScale)
                color: "#38BDF8"

                scale: (!root._reducedMotion && cardHover.hovered && root.interactive) ? 1.12 : 1.0
                Behavior on scale {
                    enabled: !root._reducedMotion
                    SpringAnimation { spring: 4.5; damping: 0.35; mass: 0.8; epsilon: 0.01 }
                }
            }

            Text {
                text: root.title
                font.family: "Segoe UI, Inter, sans-serif"
                font.pixelSize: Math.round(12 * root._fontScale)
                font.weight: 600
                color: root._highContrast ? "#FFFFFF" : ((cardHover.hovered && root.interactive) ? "#F1F5F9" : "#CBD5E1")
                Layout.fillWidth: true
                elide: Text.ElideRight
                wrapMode: Text.NoWrap

                Behavior on color {
                    ColorAnimation { duration: 160 }
                }
            }
        }

        // Content Area with fast-path layout to prevent scroll sluggishness
        Item {
            id: contentContainer
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            implicitWidth: 0
            implicitHeight: {
                if (children.length === 1) {
                    var single = children[0];
                    if (single.implicitHeight !== undefined && single.implicitHeight > 0) return single.implicitHeight;
                    if (single.height !== undefined && single.height > 0) return single.height;
                }
                var maxH = 0;
                for (var i = 0; i < children.length; ++i) {
                    var c = children[i];
                    var h = (c.implicitHeight && c.implicitHeight > 0) ? c.implicitHeight : ((c.height && c.height > 0) ? c.height : 0);
                    if (h > maxH) maxH = h;
                }
                return Math.max(maxH, childrenRect.height);
            }
        }
    }
}
