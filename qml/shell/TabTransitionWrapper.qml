import QtQuick

// Newtonian slide & fade transition container for each tab inside the main StackLayout.
Item {
    id: wrap
    required property bool active
    readonly property bool _reducedMotion: (typeof appBridge !== "undefined" && appBridge && (appBridge.reducedMotion || appBridge.disableAllAnimations))
        ? true : false
    visible: opacity > 0.001
    opacity: active ? 1.0 : 0.0
    y: _reducedMotion ? 0 : (active ? 0 : 10)
    scale: _reducedMotion ? 1.0 : (active ? 1.0 : 0.985)
    transformOrigin: Item.Center
    Behavior on opacity { NumberAnimation { duration: wrap._reducedMotion ? 0 : 220; easing.type: Easing.OutCubic } }
    Behavior on y { NumberAnimation { duration: wrap._reducedMotion ? 0 : 260; easing.type: Easing.OutBack; easing.overshoot: 1.2 } }
    Behavior on scale { NumberAnimation { duration: wrap._reducedMotion ? 0 : 260; easing.type: Easing.OutBack; easing.overshoot: 1.2 } }
}
