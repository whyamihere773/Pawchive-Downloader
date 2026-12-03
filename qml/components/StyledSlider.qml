import QtQuick
import QtQuick.Controls

// Tactile Newtonian spring-animated slider matching Pawchive Downloader's dark neon aesthetic
Slider {
    id: control

    property color accentColor: "#38BDF8"
    property color accentEndColor: "#0EA5E9"
    property color trackColor: "#0E1625"
    property color trackBorderColor: "#1F2D45"
    property int tickCount: 0
    property string minLabel: ""
    property string maxLabel: ""

    implicitWidth: 200
    implicitHeight: (minLabel !== "" || maxLabel !== "") ? 38 : 28
    hoverEnabled: true

    background: Item {
        x: control.leftPadding
        y: control.topPadding + (control.minLabel !== "" || control.maxLabel !== "" ? 11 : control.availableHeight / 2) - 4
        width: control.availableWidth
        height: 8

        // Track shell
        Rectangle {
            id: trackBg
            anchors.fill: parent
            radius: 4
            color: control.trackColor
            border.color: (control.hovered || control.pressed) ? Qt.rgba(control.accentColor.r, control.accentColor.g, control.accentColor.b, 0.55) : control.trackBorderColor
            border.width: 1
            Behavior on border.color { ColorAnimation { duration: 150 } }
        }

        // Filled gradient bar
        Rectangle {
            id: fillBar
            height: parent.height
            width: Math.max(8, control.visualPosition * parent.width)
            radius: 4
            opacity: control.enabled ? 1.0 : 0.35
            Behavior on opacity { NumberAnimation { duration: 150 } }

            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0.0; color: control.accentEndColor }
                GradientStop { position: 1.0; color: control.accentColor }
            }

            // Subtle top specular highlight
            Rectangle {
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: 1
                height: 2
                radius: 1
                color: "#FFFFFF"
                opacity: 0.22
            }
        }

        // Optional subtle tick marks
        Repeater {
            model: control.tickCount > 1 ? control.tickCount : 0
            Rectangle {
                readonly property real frac: index / (control.tickCount - 1)
                x: frac * (trackBg.width - width)
                anchors.verticalCenter: trackBg.verticalCenter
                width: 3
                height: 3
                radius: 1.5
                color: frac <= control.visualPosition ? "#0B1120" : "#334155"
                opacity: 0.65
            }
        }

        // Optional min/max range captions below track
        Text {
            visible: control.minLabel !== ""
            anchors.left: parent.left
            anchors.top: parent.bottom
            anchors.topMargin: 5
            text: control.minLabel
            font.family: "Segoe UI, sans-serif"
            font.pixelSize: 9
            color: "#64748B"
        }

        Text {
            visible: control.maxLabel !== ""
            anchors.right: parent.right
            anchors.top: parent.bottom
            anchors.topMargin: 5
            text: control.maxLabel
            font.family: "Segoe UI, sans-serif"
            font.pixelSize: 9
            color: "#64748B"
        }
    }

    handle: Item {
        x: control.leftPadding + control.visualPosition * (control.availableWidth - width)
        y: control.topPadding + (control.minLabel !== "" || control.maxLabel !== "" ? 11 : control.availableHeight / 2) - height / 2
        width: 28
        height: 28

        scale: control.pressed ? 1.24 : (control.hovered ? 1.12 : 1.0)
        transformOrigin: Item.Center
        Behavior on scale {
            SpringAnimation {
                spring: 5.2
                damping: 0.30
                mass: 0.65
                epsilon: 0.005
            }
        }

        // Luminous halo ring on hover / drag
        Rectangle {
            anchors.centerIn: parent
            width: 26
            height: 26
            radius: 13
            color: Qt.rgba(control.accentColor.r, control.accentColor.g, control.accentColor.b, control.pressed ? 0.24 : 0.12)
            border.color: control.accentColor
            border.width: 1
            opacity: (control.pressed || control.hovered) && control.enabled ? 1.0 : 0.0
            Behavior on opacity { NumberAnimation { duration: 140 } }
        }

        // Outer ring + dark center core for tactile hardware-knob depth
        Rectangle {
            anchors.centerIn: parent
            width: 17
            height: 17
            radius: 8.5
            color: control.enabled ? control.accentColor : "#475569"
            border.color: "#F8FAFC"
            border.width: control.pressed ? 2 : 1.5
            Behavior on border.width { NumberAnimation { duration: 110 } }

            Rectangle {
                anchors.centerIn: parent
                width: 6
                height: 6
                radius: 3
                color: "#0B1120"
                opacity: 0.55
            }
        }
    }
}
