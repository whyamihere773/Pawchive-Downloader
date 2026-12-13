import QtQuick
import QtQuick.Controls
import "A11yPalette.js" as A11yPalette

Button {
    id: control

    property string variant: "default" // "primary", "success", "danger", "ghost", "outline", "default"
    property string iconText: ""
    property int customRadius: 8
    property string tooltip: ""

    readonly property bool _reducedMotion: (typeof appBridge !== "undefined" && appBridge && (appBridge.reducedMotion || appBridge.disableAllAnimations)) ? true : false
    readonly property bool _highContrast: (typeof appBridge !== "undefined" && appBridge && appBridge.highContrastMode !== undefined) ? appBridge.highContrastMode : false
    readonly property real _fontScale: (typeof appBridge !== "undefined" && appBridge && appBridge.fontScale !== undefined) ? appBridge.fontScale : 1.0
    readonly property string _cbMode: (typeof appBridge !== "undefined" && appBridge && appBridge.colorBlindMode) ? appBridge.colorBlindMode : "none"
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
    font.weight: Font.Medium
    implicitHeight: Math.max(34, Math.round(34 * control._fontScale))
    implicitWidth: Math.max(control.text.length > 0 ? 80 : 32, contentItem.implicitWidth + (control.text.length > 0 ? 20 : 12))

    // Fluid Newtonian Spring Scale on Hover & Press (disabled under Reduced Motion)
    scale: control._reducedMotion ? 1.0 : (control.down ? 0.945 : (control.hovered ? 1.025 : 1.0))
    transformOrigin: Item.Center

    Behavior on scale {
        enabled: !control._reducedMotion
        SpringAnimation {
            spring: 5.2
            damping: 0.35
            mass: 0.75
            epsilon: 0.005
        }
    }

    contentItem: Row {
        spacing: 6
        anchors.centerIn: parent

        Text {
            text: control.iconText
            visible: control.iconText.length > 0
            font.pixelSize: Math.round(13 * control._fontScale)
            anchors.verticalCenter: parent.verticalCenter
            color: control.textColor()

            // Subtle micro-spring bounce on icon
            scale: (!control._reducedMotion && control.hovered) ? 1.1 : 1.0
            Behavior on scale {
                enabled: !control._reducedMotion
                NumberAnimation { duration: 180; easing.type: Easing.OutBack; easing.overshoot: 1.6 }
            }
        }

        Text {
            text: control.text
            font: control.font
            color: control.textColor()
            anchors.verticalCenter: parent.verticalCenter
        }
    }

    background: Rectangle {
        implicitWidth: control.implicitWidth
        implicitHeight: control.implicitHeight
        radius: control.customRadius
        color: control.backgroundColor()
        border.color: control.borderColor()
        border.width: control._highContrast ? 1.5 : 1

        // Soft dynamic glow aura on hover OR high-visibility keyboard focus ring
        Rectangle {
            anchors.fill: parent
            anchors.margins: (control._strongFocus && control.activeFocus) ? -3 : -2
            radius: control.customRadius + ((control._strongFocus && control.activeFocus) ? 3 : 2)
            color: "transparent"
            border.color: (control._strongFocus && control.activeFocus)
                ? (control._highContrast ? "#FACC15" : "#38BDF8")
                : control.glowColor()
            border.width: (control._strongFocus && control.activeFocus) ? 2.5 : 1.5
            opacity: (control._strongFocus && control.activeFocus) ? 1.0 : (control.hovered && !control.down ? 0.6 : 0.0)
            z: -1

            Behavior on opacity {
                NumberAnimation { duration: control._reducedMotion ? 0 : 200; easing.type: Easing.OutCubic }
            }
        }

        Behavior on color {
            ColorAnimation { duration: control._reducedMotion ? 0 : 160; easing.type: Easing.OutCubic }
        }
        Behavior on border.color {
            ColorAnimation { duration: control._reducedMotion ? 0 : 160; easing.type: Easing.OutCubic }
        }
    }

    function glowColor() {
        if (variant === "primary") return "#38BDF8"
        if (variant === "success") return A11yPalette.statusColor("success", control._cbMode)
        if (variant === "danger") return A11yPalette.statusColor("danger", control._cbMode)
        return control._highContrast ? "#94A3B8" : "#475569"
    }

    function backgroundColor() {
        if (!control.enabled) return "#1F232B"

        if (variant === "primary") {
            return control.down ? "#0284C7" : (control.hovered ? "#0EA5E9" : "#38BDF8")
        } else if (variant === "success") {
            var sc = A11yPalette.statusColor("success", control._cbMode)
            var sch = A11yPalette.statusColor("successHover", control._cbMode)
            return control.down ? Qt.darker(sch, 1.15) : (control.hovered ? sch : sc)
        } else if (variant === "danger") {
            var dc = A11yPalette.statusColor("danger", control._cbMode)
            var dch = A11yPalette.statusColor("dangerHover", control._cbMode)
            return control.down ? Qt.darker(dch, 1.15) : (control.hovered ? dch : dc)
        } else if (variant === "ghost") {
            return control.hovered ? "#242B38" : "transparent"
        } else if (variant === "outline") {
            return control.hovered ? "#242B38" : "#181B22"
        }
        // default
        return control.down ? "#1E222A" : (control.hovered ? "#2C3340" : "#222732")
    }

    function borderColor() {
        if (!control.enabled) return "#2A303C"
        if (variant === "primary" && (control.hovered || control.down)) return "#38BDF8"
        if (variant === "outline") return control.hovered ? "#38BDF8" : (control._highContrast ? "#64748B" : "#374151")
        if (variant === "ghost") return control._highContrast ? "#475569" : "transparent"
        return control.hovered ? (control._highContrast ? "#94A3B8" : "#475569") : (control._highContrast ? "#52627A" : "#333A48")
    }

    function textColor() {
        if (!control.enabled) return "#64748B"
        if (variant === "primary") return "#0F172A"
        if (variant === "success") return "#FFFFFF"
        if (variant === "danger") return "#FFFFFF"
        if (variant === "ghost" && control.hovered) return "#38BDF8"
        return "#E2E8F0"
    }
}
