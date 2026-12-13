import QtQuick
import QtQuick.Controls
import "ScrollPhysics.js" as ScrollPhysics

Flickable {
    id: flickRoot

    clip: true
    boundsBehavior: Flickable.StopAtBounds
    flickableDirection: Flickable.VerticalFlick
    readonly property real contentRatio: Math.max(1.0, contentHeight / Math.max(1, height))

    flickDeceleration: ScrollPhysics.flickDecel(contentRatio)
    maximumFlickVelocity: ScrollPhysics.maxFlickVel(contentRatio)

    property real targetContentY: contentY
    readonly property bool isScrolling: moving || flicking
    property bool smoothScrollEnabled: (typeof appBridge !== "undefined" && appBridge && appBridge.disableAllAnimations)
        ? false
        : ((typeof appBridge !== "undefined" && appBridge && appBridge.smoothScrollingEnabled !== undefined)
            ? appBridge.smoothScrollingEnabled
            : true)
    property real scrollSpeedMult: (typeof appBridge !== "undefined" && appBridge && appBridge.scrollSpeedMultiplier !== undefined)
        ? appBridge.scrollSpeedMultiplier
        : 1.0
    property bool alwaysVisibleScrollbar: (typeof appBridge !== "undefined" && appBridge && appBridge.alwaysShowScrollbars !== undefined)
        ? appBridge.alwaysShowScrollbars
        : false
    property bool reducedMotion: (typeof appBridge !== "undefined" && appBridge && (appBridge.reducedMotion || appBridge.disableAllAnimations))
        ? true
        : false
    property alias verticalScrollBar: vScrollBar
    property real _lastWheelTime: 0
    property real _wheelMomentum: 1.0
    property real _scrollStreak: 0
    property int _lastWheelDir: 0

    ScrollBar.vertical: ScrollBar {
        id: vScrollBar
        active: flickRoot.alwaysVisibleScrollbar || flickRoot.moving || flickRoot.flicking || vScrollHover.hovered
        policy: flickRoot.alwaysVisibleScrollbar ? ScrollBar.AlwaysOn : ScrollBar.AsNeeded
        width: flickRoot.alwaysVisibleScrollbar ? 9 : 7
        HoverHandler { id: vScrollHover }

        contentItem: Rectangle {
            implicitWidth: flickRoot.alwaysVisibleScrollbar ? 9 : 7
            radius: flickRoot.alwaysVisibleScrollbar ? 4.5 : 3.5
            color: vScrollBar.pressed ? "#38BDF8" : (vScrollBar.hovered ? "#0EA5E9" : (vScrollBar.active ? "#38BDF8" : "#64748B"))
            opacity: flickRoot.contentHeight > flickRoot.height
                ? (flickRoot.alwaysVisibleScrollbar ? 0.85 : (vScrollBar.active ? 0.85 : 0.35))
                : 0.0
            Behavior on opacity { NumberAnimation { duration: flickRoot.reducedMotion ? 0 : 180 } }
            Behavior on color { ColorAnimation { duration: flickRoot.reducedMotion ? 0 : 150 } }
        }

        background: Rectangle {
            implicitWidth: flickRoot.alwaysVisibleScrollbar ? 9 : 7
            radius: flickRoot.alwaysVisibleScrollbar ? 4.5 : 3.5
            color: "#0F172A"
            opacity: flickRoot.contentHeight > flickRoot.height ? (flickRoot.alwaysVisibleScrollbar ? 0.45 : 0.25) : 0.0
            Behavior on opacity { NumberAnimation { duration: flickRoot.reducedMotion ? 0 : 180 } }
        }
    }

    WheelHandler {
        id: wheelHandler
        target: null
        acceptedDevices: PointerDevice.Mouse
        onWheel: function(event) {
            if (ScrollPhysics.applyWheelFlick(flickRoot, event.angleDelta.y, flickRoot.smoothScrollEnabled, flickRoot.scrollSpeedMult)) {
                event.accepted = true
            }
        }
    }
}
