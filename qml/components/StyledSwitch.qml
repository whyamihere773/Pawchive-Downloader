import QtQuick
import QtQuick.Controls

// StyledSwitch — dark-theme pill toggle matching Pawchive's slate palette.
// Usage:
//   StyledSwitch {
//       label: "Enable Feature"
//       accentColor: "#38BDF8"
//       checked: bridge.someFlag
//       onToggled: bridge.someFlag = checked
//   }
Item {
    id: root

    property bool checked: false
    property string label: ""
    property string tooltip: ""
    property color accentColor: "#38BDF8"

    readonly property bool _reducedMotion: (typeof appBridge !== "undefined" && appBridge && (appBridge.reducedMotion || appBridge.disableAllAnimations)) ? true : false
    readonly property bool _highContrast: (typeof appBridge !== "undefined" && appBridge && appBridge.highContrastMode !== undefined) ? appBridge.highContrastMode : false
    readonly property real _fontScale: (typeof appBridge !== "undefined" && appBridge && appBridge.fontScale !== undefined) ? appBridge.fontScale : 1.0
    readonly property bool _strongFocus: (typeof appBridge !== "undefined" && appBridge && appBridge.strongFocusOutlines !== undefined) ? appBridge.strongFocusOutlines : false
    readonly property bool _tipsOn: (typeof appBridge !== "undefined" && appBridge && appBridge.tooltipsEnabled !== undefined) ? appBridge.tooltipsEnabled : true
    readonly property int _tipDelay: (typeof appBridge !== "undefined" && appBridge && appBridge.tooltipDelayMs !== undefined) ? appBridge.tooltipDelayMs : 450

    signal toggled(bool isChecked)

    activeFocusOnTab: true
    Keys.onSpacePressed: function(e) {
        if (!root.enabled) return
        root.checked = !root.checked
        root.toggled(root.checked)
        e.accepted = true
    }
    Keys.onReturnPressed: function(e) {
        if (!root.enabled) return
        root.checked = !root.checked
        root.toggled(root.checked)
        e.accepted = true
    }

    implicitWidth: row.implicitWidth
    implicitHeight: 24

    opacity: root.enabled ? 1.0 : 0.45
    Behavior on opacity { NumberAnimation { duration: root._reducedMotion ? 0 : 150 } }

    Row {
        id: row
        anchors.verticalCenter: parent.verticalCenter
        spacing: 8

        // Track
        Rectangle {
            id: track
            width: 38
            height: 22
            radius: 11
            anchors.verticalCenter: parent.verticalCenter
            color: root.checked ? root.accentColor : "#252D3D"
            border.color: (root._strongFocus && root.activeFocus)
                ? (root._highContrast ? "#FACC15" : "#38BDF8")
                : (root.checked ? Qt.darker(root.accentColor, 1.15) : (root._highContrast ? "#64748B" : "#334155"))
            border.width: (root._strongFocus && root.activeFocus) ? 2.5 : (root._highContrast ? 1.5 : 1)

            Behavior on color  { ColorAnimation { duration: root._reducedMotion ? 0 : 160; easing.type: Easing.OutCubic } }
            Behavior on border.color { ColorAnimation { duration: root._reducedMotion ? 0 : 160 } }

            // Inner glow ring when on
            Rectangle {
                anchors.fill: parent
                radius: parent.radius
                color: "transparent"
                border.color: root.checked ? Qt.lighter(root.accentColor, 1.3) : "transparent"
                border.width: 1
                opacity: 0.35
                Behavior on border.color { ColorAnimation { duration: root._reducedMotion ? 0 : 160 } }
            }

            // Thumb
            Rectangle {
                id: thumb
                width: 16
                height: 16
                radius: 8
                anchors.verticalCenter: parent.verticalCenter
                x: root.checked ? parent.width - width - 3 : 3
                color: root.checked ? "white" : (root._highContrast ? "#CBD5E1" : "#94A3B8")

                Behavior on x {
                    enabled: !root._reducedMotion
                    SpringAnimation {
                        spring: 4.2
                        damping: 0.38
                        mass: 0.8
                        epsilon: 0.25
                    }
                }
                Behavior on color { ColorAnimation { duration: root._reducedMotion ? 0 : 160 } }

                scale: root._reducedMotion ? 1.0 : (switchArea.pressed ? 0.86 : (switchArea.containsMouse ? 1.08 : 1.0))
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
            }

            MouseArea {
                id: switchArea
                anchors.fill: parent
                hoverEnabled: true
                enabled: root.enabled
                cursorShape: Qt.PointingHandCursor
                onClicked: {
                    root.checked = !root.checked
                    root.toggled(root.checked)
                }
            }
        }

        // Label
        Text {
            visible: root.label.length > 0
            text: root.label
            font.family: "Segoe UI, sans-serif"
            font.pixelSize: Math.round(12 * root._fontScale)
            anchors.verticalCenter: parent.verticalCenter
            color: root._highContrast
                ? (root.checked ? "#FFFFFF" : "#CBD5E1")
                : (root.checked ? "#E2E8F0" : "#64748B")
            Behavior on color { ColorAnimation { duration: root._reducedMotion ? 0 : 160 } }
        }
    }

    // Tooltip
    ToolTip {
        visible: root._tipsOn && root.tooltip.length > 0 && switchArea.containsMouse
        text: root.tooltip
        delay: root._tipDelay
        timeout: 5000
    }
}
