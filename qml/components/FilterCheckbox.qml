import QtQuick
import QtQuick.Controls

Item {
    id: root

    property string label: ""
    property string iconText: ""
    property bool checked: false
    property color activeColor: "#38BDF8"
    property string tooltip: ""

    readonly property bool _reducedMotion: (typeof appBridge !== "undefined" && appBridge && (appBridge.reducedMotion || appBridge.disableAllAnimations)) ? true : false
    readonly property bool _highContrast: (typeof appBridge !== "undefined" && appBridge && appBridge.highContrastMode !== undefined) ? appBridge.highContrastMode : false
    readonly property real _fontScale: (typeof appBridge !== "undefined" && appBridge && appBridge.fontScale !== undefined) ? appBridge.fontScale : 1.0
    readonly property bool _strongFocus: (typeof appBridge !== "undefined" && appBridge && appBridge.strongFocusOutlines !== undefined) ? appBridge.strongFocusOutlines : false
    readonly property bool _tipsOn: (typeof appBridge !== "undefined" && appBridge && appBridge.tooltipsEnabled !== undefined) ? appBridge.tooltipsEnabled : true
    readonly property int _tipDelay: (typeof appBridge !== "undefined" && appBridge && appBridge.tooltipDelayMs !== undefined) ? appBridge.tooltipDelayMs : 450

    activeFocusOnTab: true
    Keys.onSpacePressed: function(e) { root.toggled(!root.checked); root.clicked(); e.accepted = true }
    Keys.onReturnPressed: function(e) { root.toggled(!root.checked); root.clicked(); e.accepted = true }

    ToolTip {
        text: root.tooltip
        visible: root._tipsOn && root.tooltip.length > 0 && mouseArea.containsMouse
        delay: root._tipDelay
        timeout: 5000
    }

    signal toggled(bool isChecked)
    signal clicked()

    implicitHeight: Math.max(28, Math.round(28 * root._fontScale))
    implicitWidth: rowLayout.implicitWidth + 16

    // Physical Newtonian Spring on Press / Hover
    scale: root._reducedMotion ? 1.0 : (mouseArea.pressed ? 0.93 : (mouseArea.containsMouse ? 1.04 : 1.0))
    transformOrigin: Item.Center

    Behavior on scale {
        enabled: !root._reducedMotion
        SpringAnimation {
            spring: 4.5
            damping: 0.35
            mass: 0.8
            epsilon: 0.01
        }
    }

    Rectangle {
        id: bg
        anchors.fill: parent
        radius: 6
        color: root.checked ? Qt.rgba(root.activeColor.r, root.activeColor.g, root.activeColor.b, 0.18) : (mouseArea.containsMouse ? "#222733" : "#181B24")
        border.color: (root._strongFocus && root.activeFocus)
            ? (root._highContrast ? "#FACC15" : "#38BDF8")
            : (root.checked ? root.activeColor : (mouseArea.containsMouse ? "#64748B" : (root._highContrast ? "#52627A" : "#2E3544")))
        border.width: (root._strongFocus && root.activeFocus) ? 2.5 : (root.checked || root._highContrast ? 1.5 : 1)

        Behavior on color { ColorAnimation { duration: root._reducedMotion ? 0 : 160; easing.type: Easing.OutCubic } }
        Behavior on border.color { ColorAnimation { duration: root._reducedMotion ? 0 : 160; easing.type: Easing.OutCubic } }

        Row {
            id: rowLayout
            spacing: 6
            anchors.centerIn: parent

            Text {
                text: root.iconText
                visible: root.iconText.length > 0
                font.pixelSize: Math.round(12 * root._fontScale)
                anchors.verticalCenter: parent.verticalCenter
                color: root.checked ? root.activeColor : (root._highContrast ? "#CBD5E1" : "#94A3B8")

                scale: root._reducedMotion ? 1.0 : (root.checked ? 1.15 : (mouseArea.containsMouse ? 1.08 : 1.0))
                Behavior on scale {
                    enabled: !root._reducedMotion
                    SpringAnimation { spring: 4.5; damping: 0.35; mass: 0.8; epsilon: 0.01 }
                }
            }

            Text {
                text: root.label
                font.family: "Segoe UI, Inter, sans-serif"
                font.pixelSize: Math.round(11 * root._fontScale)
                font.weight: root.checked ? 600 : Font.Medium
                color: root.checked ? "#F8FAFC" : (root._highContrast ? "#E2E8F0" : "#94A3B8")
                anchors.verticalCenter: parent.verticalCenter

                Behavior on color { ColorAnimation { duration: root._reducedMotion ? 0 : 150 } }
            }
        }

        MouseArea {
            id: mouseArea
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: {
                root.toggled(!root.checked)
                root.clicked()
            }
        }
    }
}
