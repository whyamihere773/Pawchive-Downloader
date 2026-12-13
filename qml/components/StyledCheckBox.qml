import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

CheckBox {
    id: control

    property color accentColor: "#38BDF8"
    property string tooltip: ""

    readonly property bool _reducedMotion: (typeof appBridge !== "undefined" && appBridge && (appBridge.reducedMotion || appBridge.disableAllAnimations)) ? true : false
    readonly property bool _highContrast: (typeof appBridge !== "undefined" && appBridge && appBridge.highContrastMode !== undefined) ? appBridge.highContrastMode : false
    readonly property real _fontScale: (typeof appBridge !== "undefined" && appBridge && appBridge.fontScale !== undefined) ? appBridge.fontScale : 1.0
    readonly property bool _strongFocus: (typeof appBridge !== "undefined" && appBridge && appBridge.strongFocusOutlines !== undefined) ? appBridge.strongFocusOutlines : false
    readonly property bool _tipsOn: (typeof appBridge !== "undefined" && appBridge && appBridge.tooltipsEnabled !== undefined) ? appBridge.tooltipsEnabled : true
    readonly property int _tipDelay: (typeof appBridge !== "undefined" && appBridge && appBridge.tooltipDelayMs !== undefined) ? appBridge.tooltipDelayMs : 450

    ToolTip {
        text: control.tooltip
        visible: control._tipsOn && control.tooltip.length > 0 && control.hovered
        delay: control._tipDelay
        timeout: 5000
    }

    font.family: "Segoe UI, Inter, sans-serif"
    font.pixelSize: Math.round(12 * control._fontScale)
    spacing: 8
    Layout.fillWidth: true
    Layout.preferredWidth: 0
    Layout.minimumWidth: 0

    indicator: Rectangle {
        implicitWidth: 18
        implicitHeight: 18
        x: control.leftPadding
        anchors.verticalCenter: parent.verticalCenter
        radius: 4
        color: control.checked ? control.accentColor : "#14171F"
        border.color: (control._strongFocus && control.activeFocus)
            ? (control._highContrast ? "#FACC15" : "#38BDF8")
            : (control.checked ? control.accentColor : (control.hovered ? "#94A3B8" : (control._highContrast ? "#64748B" : "#333A48")))
        border.width: (control._strongFocus && control.activeFocus) ? 2.5 : (control.checked || control._highContrast ? 1.5 : 1)

        scale: control._reducedMotion ? 1.0 : (control.down ? 0.90 : (control.hovered ? 1.08 : 1.0))
        transformOrigin: Item.Center

        Behavior on scale {
            enabled: !control._reducedMotion
            SpringAnimation {
                spring: 5.2
                damping: 0.32
                mass: 0.65
                epsilon: 0.005
            }
        }
        Behavior on color {
            ColorAnimation { duration: control._reducedMotion ? 0 : 140; easing.type: Easing.OutCubic }
        }
        Behavior on border.color {
            ColorAnimation { duration: control._reducedMotion ? 0 : 140; easing.type: Easing.OutCubic }
        }

        // Checkmark symbol with spring pop-in
        Text {
            anchors.centerIn: parent
            text: "✓"
            color: "#0F172A"
            font.bold: true
            font.pixelSize: 12
            scale: control.checked ? 1.0 : (control._reducedMotion ? 1.0 : 0.2)
            opacity: control.checked ? 1.0 : 0.0

            Behavior on scale {
                enabled: !control._reducedMotion
                SpringAnimation {
                    spring: 5.5
                    damping: 0.30
                    mass: 0.6
                    epsilon: 0.005
                }
            }
            Behavior on opacity {
                NumberAnimation { duration: control._reducedMotion ? 0 : 140; easing.type: Easing.OutCubic }
            }
        }
    }

    contentItem: Text {
        text: control.text
        font: control.font
        color: control._highContrast
            ? (control.checked ? "#FFFFFF" : "#E2E8F0")
            : (control.checked ? "#F1F5F9" : (control.hovered ? "#CBD5E1" : "#94A3B8"))
        verticalAlignment: Text.AlignVCenter
        leftPadding: control.indicator.width + control.spacing
        wrapMode: Text.WordWrap
        elide: Text.ElideRight

        Behavior on color {
            ColorAnimation { duration: control._reducedMotion ? 0 : 140 }
        }
    }
}
