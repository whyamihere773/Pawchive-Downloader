import QtQuick
import QtQuick.Controls

TextField {
    id: control

    property string leadingIcon: ""
    property bool showClearButton: true
    property int customRadius: 8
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
    font.pixelSize: Math.round(13 * control._fontScale)
    color: control._highContrast ? "#FFFFFF" : "#F1F5F9"
    placeholderTextColor: control._highContrast ? "#94A3B8" : "#64748B"
    selectByMouse: true
    selectedTextColor: "#FFFFFF"
    selectionColor: "#0284C7"
    verticalAlignment: TextInput.AlignVCenter
    clip: true
    implicitHeight: Math.max(34, Math.round(34 * control._fontScale))

    leftPadding: leadingIcon.length > 0 ? 32 : 12
    rightPadding: (showClearButton && !control.readOnly && control.text.length > 0) ? 30 : 12

    // Leading icon
    Text {
        anchors.left: parent.left
        anchors.leftMargin: 10
        anchors.verticalCenter: parent.verticalCenter
        text: control.leadingIcon
        color: control.activeFocus ? "#38BDF8" : "#64748B"
        font.pixelSize: 13
        visible: control.leadingIcon.length > 0
    }

    // Clear text button
    Rectangle {
        id: clearBtn
        width: 18
        height: 18
        radius: 9
        color: clearMouse.containsMouse ? "#374151" : "#1F2937"
        anchors.right: parent.right
        anchors.rightMargin: 8
        anchors.verticalCenter: parent.verticalCenter
        visible: control.showClearButton && !control.readOnly && control.text.length > 0

        scale: clearMouse.pressed ? 0.85 : (clearMouse.containsMouse ? 1.15 : 1.0)
        transformOrigin: Item.Center

        Behavior on scale {
            NumberAnimation { duration: 160; easing.type: Easing.OutBack; easing.overshoot: 1.6 }
        }
        Behavior on color {
            ColorAnimation { duration: 120 }
        }

        Text {
            anchors.centerIn: parent
            text: "×"
            color: clearMouse.containsMouse ? "#F8FAFC" : "#94A3B8"
            font.pixelSize: 13
            font.bold: true
        }

        MouseArea {
            id: clearMouse
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: {
                control.text = ""
                control.textEdited()
                control.editingFinished()
                control.forceActiveFocus()
            }
        }
    }

    // Right-click context menu handler
    TextBarContextArea {
        id: rightClickArea
        target: control
        anchors.rightMargin: (showClearButton && !control.readOnly && control.text.length > 0) ? 30 : 0
    }

    background: Rectangle {
        implicitWidth: 200
        implicitHeight: control.implicitHeight
        radius: control.customRadius
        color: control.activeFocus ? "#0E1118" : (control.hovered ? "#161922" : "#14171F")
        border.color: control.activeFocus
            ? (control._strongFocus && control._highContrast ? "#FACC15" : "#38BDF8")
            : (control.hovered ? (control._highContrast ? "#94A3B8" : "#475569") : (control._highContrast ? "#52627A" : "#2E3544"))
        border.width: control.activeFocus ? (control._strongFocus ? 2.5 : 1.5) : (control._highContrast ? 1.5 : 1)

        // Dynamic focus glow / strong focus ring
        Rectangle {
            anchors.fill: parent
            anchors.margins: control._strongFocus ? -3 : -2
            radius: control.customRadius + (control._strongFocus ? 3 : 2)
            color: "transparent"
            border.color: (control._strongFocus && control._highContrast) ? "#FACC15" : "#38BDF8"
            border.width: control._strongFocus ? 2.5 : 1.5
            opacity: control.activeFocus ? (control._strongFocus ? 0.95 : 0.4) : 0.0
            z: -1

            Behavior on opacity {
                NumberAnimation { duration: control._reducedMotion ? 0 : 180; easing.type: Easing.OutCubic }
            }
        }

        Behavior on color {
            ColorAnimation { duration: control._reducedMotion ? 0 : 160; easing.type: Easing.OutCubic }
        }
        Behavior on border.color {
            ColorAnimation { duration: control._reducedMotion ? 0 : 160; easing.type: Easing.OutCubic }
        }
    }
}
