import QtQuick
import QtQuick.Controls

// Dropdown styled like the ones in Settings. model: [{ text: "...", value: "..." }, ...]
ComboBox {
    id: control

    property var value: ""            // the selected item's value
    property string tooltip: ""
    signal valuePicked(var value)

    readonly property bool _reducedMotion: (typeof appBridge !== "undefined" && appBridge && (appBridge.reducedMotion || appBridge.disableAllAnimations)) ? true : false
    readonly property bool _highContrast: (typeof appBridge !== "undefined" && appBridge && appBridge.highContrastMode !== undefined) ? appBridge.highContrastMode : false
    readonly property real _fontScale: (typeof appBridge !== "undefined" && appBridge && appBridge.fontScale !== undefined) ? appBridge.fontScale : 1.0
    readonly property bool _strongFocus: (typeof appBridge !== "undefined" && appBridge && appBridge.strongFocusOutlines !== undefined) ? appBridge.strongFocusOutlines : false
    readonly property bool _tipsOn: (typeof appBridge !== "undefined" && appBridge && appBridge.tooltipsEnabled !== undefined) ? appBridge.tooltipsEnabled : true
    readonly property int _tipDelay: (typeof appBridge !== "undefined" && appBridge && appBridge.tooltipDelayMs !== undefined) ? appBridge.tooltipDelayMs : 450

    textRole: "text"
    valueRole: "value"
    implicitHeight: Math.max(30, Math.round(30 * control._fontScale))
    implicitWidth: 170
    hoverEnabled: true

    currentIndex: {
        for (var i = 0; i < (model ? model.length : 0); i++) {
            if (String(model[i].value) === String(control.value)) return i
        }
        return 0
    }
    onActivated: function(index) {
        if (model && model[index]) control.valuePicked(model[index].value)
    }

    ToolTip {
        text: control.tooltip
        visible: control._tipsOn && control.tooltip.length > 0 && control.hovered && !control.popup.visible
        delay: control._tipDelay
        timeout: 5000
    }

    background: Rectangle {
        color: control.hovered ? "#1A2130" : "#141923"
        border.color: (control._strongFocus && control.activeFocus)
            ? (control._highContrast ? "#FACC15" : "#38BDF8")
            : ((control.activeFocus || control.popup.visible) ? "#38BDF8" : (control._highContrast ? "#64748B" : "#283042"))
        border.width: (control._strongFocus && control.activeFocus) ? 2.5 : (control._highContrast ? 1.5 : 1)
        radius: 6
        Behavior on color { ColorAnimation { duration: control._reducedMotion ? 0 : 120 } }
    }

    contentItem: Text {
        leftPadding: 10
        rightPadding: control.indicator.width + 14
        text: control.displayText
        font.family: "Segoe UI, sans-serif"
        font.pixelSize: Math.round(11 * control._fontScale)
        color: control._highContrast ? "#FFFFFF" : "#F1F5F9"
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
    }

    indicator: Canvas {
        x: control.width - width - 9
        y: (control.height - height) / 2
        width: 10; height: 6
        contextType: "2d"
        onPaint: {
            var ctx = getContext("2d")
            ctx.clearRect(0, 0, width, height)
            ctx.fillStyle = "#94A3B8"
            ctx.beginPath()
            ctx.moveTo(0, 0)
            ctx.lineTo(width, 0)
            ctx.lineTo(width / 2, height)
            ctx.closePath()
            ctx.fill()
        }
    }

    popup: Popup {
        y: control.height + 2
        width: Math.max(control.width, 160)
        implicitHeight: contentItem.implicitHeight + 10
        padding: 4
        background: Rectangle {
            color: "#141923"
            border.color: "#283042"
            border.width: 1
            radius: 6
        }
        contentItem: ListView {
            clip: true
            implicitHeight: Math.min(contentHeight, 300)
            model: control.popup.visible ? control.delegateModel : null
            currentIndex: control.highlightedIndex
        }
    }

    delegate: ItemDelegate {
        width: control.popup.width - 8
        height: 30
        highlighted: control.highlightedIndex === index
        contentItem: Text {
            text: modelData.text
            font.family: "Segoe UI, sans-serif"
            font.pixelSize: 11
            font.weight: control.currentIndex === index ? Font.DemiBold : Font.Normal
            color: (highlighted || control.currentIndex === index) ? "#38BDF8" : "#CBD5E1"
            verticalAlignment: Text.AlignVCenter
        }
        background: Rectangle {
            color: highlighted ? "#1E293B" : "transparent"
            radius: 4
        }
    }
}
