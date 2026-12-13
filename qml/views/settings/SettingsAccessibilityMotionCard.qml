import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../../components"

CardSection {
    id: motionCard
    required property var view
    function tr(key, fallback) { return view ? view.tr(key, fallback) : (fallback !== undefined ? fallback : key) }
    Layout.fillWidth: true
    interactive: !motionCard.view.isScrolling
    title: tr("section_motion_scrolling", "Motion & Scrolling")
    iconText: "🖱️"
    entranceOffsetY: motionCard.view.tabEntranceOffsetY
    entranceOpacity: motionCard.view.tabEntranceOpacity

    readonly property bool isSmooth: motionCard.view.bridge ? motionCard.view.bridge.smoothScrollingEnabled : true
    readonly property real scrollSpeed: motionCard.view.bridge ? motionCard.view.bridge.scrollSpeedMultiplier : 1.0
    readonly property bool reducedMotionOn: motionCard.view.bridge ? motionCard.view.bridge.reducedMotion : false
    readonly property bool disableAllAnimOn: motionCard.view.bridge ? motionCard.view.bridge.disableAllAnimations : false
    readonly property bool noAutoplayOn: motionCard.view.bridge ? motionCard.view.bridge.disableAutoplayMedia : false
    readonly property bool _hc: motionCard.view.bridge ? motionCard.view.bridge.highContrastMode : false

    ColumnLayout {
        width: parent.width
        spacing: 12

        // 1. Smooth Scrolling & Acceleration
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: smoothScrollCol.implicitHeight + 20
            radius: 8
            color: "#111724"
            border.color: motionCard.isSmooth ? (motionCard._hc ? "#52627A" : "#233147") : "#0F766E"
            border.width: motionCard._hc ? 1.5 : 1

            ColumnLayout {
                id: smoothScrollCol
                anchors.fill: parent
                anchors.margins: 10
                spacing: 8

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10

                    ColumnLayout {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        spacing: 2

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            Text {
                                text: motionCard.tr("opt_smooth_scrolling", "Smooth Scrolling & Acceleration")
                                font.family: "Segoe UI, sans-serif"
                                font.pixelSize: 12
                                font.weight: 600
                                color: "#F1F5F9"
                                elide: Text.ElideRight
                                Layout.fillWidth: true
                            }

                            Rectangle {
                                implicitHeight: 20
                                implicitWidth: smoothModeBadge.implicitWidth + 14
                                radius: 10
                                color: motionCard.isSmooth ? "#0F2942" : "#0D2B27"
                                border.color: motionCard.isSmooth ? "#0284C7" : "#14B8A6"
                                border.width: 1

                                Text {
                                    id: smoothModeBadge
                                    anchors.centerIn: parent
                                    text: motionCard.isSmooth
                                        ? motionCard.tr("badge_scroll_smooth", "Smooth Physics")
                                        : motionCard.tr("badge_scroll_fixed", "Fixed-Step")
                                    font.family: "Segoe UI, sans-serif"
                                    font.pixelSize: 9
                                    font.weight: 600
                                    color: motionCard.isSmooth ? "#38BDF8" : "#5EEAD4"
                                }
                            }
                        }

                        Text {
                            text: motionCard.tr(
                                "opt_smooth_scrolling_desc",
                                "Uses momentum and speed acceleration when scrolling with the mouse wheel. Turn off for crisp, instant fixed-step scrolling that is easier to read while scrolling."
                            )
                            font.family: "Segoe UI, sans-serif"
                            font.pixelSize: 11
                            color: motionCard._hc ? "#CBD5E1" : "#94A3B8"
                            wrapMode: Text.WordWrap
                            Layout.fillWidth: true
                        }
                    }

                    StyledSwitch {
                        id: smoothScrollingSwitch
                        objectName: "smoothScrollingSwitch"
                        checked: motionCard.isSmooth && !motionCard.disableAllAnimOn
                        enabled: !motionCard.disableAllAnimOn
                        accentColor: "#38BDF8"
                        onToggled: function(v) { if (motionCard.view.bridge) motionCard.view.bridge.smoothScrollingEnabled = v }
                    }
                }

                Rectangle {
                    visible: !motionCard.isSmooth
                    Layout.fillWidth: true
                    implicitHeight: fixedStepHintRow.implicitHeight + 10
                    radius: 6
                    color: "#0B2220"
                    border.color: "#115E59"
                    border.width: 1

                    RowLayout {
                        id: fixedStepHintRow
                        anchors.fill: parent
                        anchors.margins: 5
                        spacing: 6
                        Text { text: "✓"; font.pixelSize: 11; font.bold: true; color: "#2DD4BF" }
                        Text {
                            text: motionCard.tr("hint_fixed_step_active", "Fixed-step scrolling is active immediately across all lists, grids, pages, and modals with zero wheel acceleration.")
                            font.family: "Segoe UI, sans-serif"
                            font.pixelSize: 11
                            color: "#99F6E4"
                            wrapMode: Text.WordWrap
                            Layout.fillWidth: true
                        }
                    }
                }
            }
        }

        // 2. Redesigned Scroll Speed Bar
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: scrollSpeedBox.implicitHeight + 22
            radius: 8
            color: "#111724"
            border.color: motionCard._hc ? "#52627A" : "#1E293B"
            border.width: motionCard._hc ? 1.5 : 1

            ColumnLayout {
                id: scrollSpeedBox
                anchors.fill: parent
                anchors.margins: 11
                spacing: 8

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8

                    ColumnLayout {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        spacing: 1
                        Text {
                            text: motionCard.tr("opt_scroll_speed", "Scroll Speed (Distance per Wheel Notch)")
                            font.family: "Segoe UI, sans-serif"
                            font.pixelSize: 12
                            font.weight: 600
                            color: "#F1F5F9"
                            elide: Text.ElideRight
                            Layout.fillWidth: true
                        }
                        Text {
                            text: motionCard.tr("opt_scroll_speed_desc", "Controls how far each mouse wheel notch scrolls in both smooth and fixed-step modes.")
                            font.family: "Segoe UI, sans-serif"
                            font.pixelSize: 10
                            color: motionCard._hc ? "#CBD5E1" : "#64748B"
                            wrapMode: Text.WordWrap
                            Layout.fillWidth: true
                        }
                    }

                    // Live readout chip
                    Rectangle {
                        implicitWidth: Math.max(52, speedChipTxt.implicitWidth + 16)
                        height: 24
                        radius: 12
                        color: "#0C1828"
                        border.color: "#0284C7"
                        border.width: 1
                        Text {
                            id: speedChipTxt
                            anchors.centerIn: parent
                            text: motionCard.scrollSpeed.toFixed(2).replace(/0$/, "") + "×"
                            font.family: "Cascadia Code, Consolas, monospace"
                            font.pixelSize: 11
                            font.weight: 700
                            color: "#38BDF8"
                        }
                    }

                    // Quick reset chip
                    Rectangle {
                        visible: Math.abs(motionCard.scrollSpeed - 1.0) >= 0.03
                        height: 24
                        implicitWidth: resetSpdTxt.implicitWidth + 14
                        radius: 6
                        color: resetSpdMa.containsMouse ? "#1E293B" : "#141A26"
                        border.color: "#2D3B52"
                        border.width: 1
                        Text {
                            id: resetSpdTxt
                            anchors.centerIn: parent
                            text: "↺ 1.0×"
                            font.pixelSize: 10
                            font.weight: 600
                            color: "#CBD5E1"
                        }
                        MouseArea {
                            id: resetSpdMa
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: if (motionCard.view.bridge) motionCard.view.bridge.scrollSpeedMultiplier = 1.0
                        }
                    }
                }

                // Step buttons + StyledSlider bar
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8

                    StyledButton {
                        text: "−"
                        variant: "outline"
                        implicitWidth: 28
                        implicitHeight: 26
                        tooltip: motionCard.tr("tip_scroll_slower", "Decrease scroll speed by 0.1×")
                        onClicked: if (motionCard.view.bridge) motionCard.view.bridge.scrollSpeedMultiplier = Math.max(0.5, Math.round((motionCard.scrollSpeed - 0.1) * 100) / 100.0)
                    }

                    StyledSlider {
                        id: scrollSpeedSlider
                        objectName: "scrollSpeedSlider"
                        Layout.fillWidth: true
                        from: 0.5
                        to: 2.0
                        stepSize: 0.05
                        tickCount: 7
                        accentColor: "#38BDF8"
                        value: motionCard.scrollSpeed
                        Binding {
                            target: scrollSpeedSlider
                            property: "value"
                            value: motionCard.scrollSpeed
                            when: !scrollSpeedSlider.pressed
                        }
                        onMoved: if (motionCard.view.bridge) motionCard.view.bridge.scrollSpeedMultiplier = Math.round(value * 20) / 20.0
                    }

                    StyledButton {
                        text: "+"
                        variant: "outline"
                        implicitWidth: 28
                        implicitHeight: 26
                        tooltip: motionCard.tr("tip_scroll_faster", "Increase scroll speed by 0.1×")
                        onClicked: if (motionCard.view.bridge) motionCard.view.bridge.scrollSpeedMultiplier = Math.min(2.0, Math.round((motionCard.scrollSpeed + 0.1) * 100) / 100.0)
                    }
                }

                // Scale labels + Quick Presets
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6

                    Text {
                        text: motionCard.tr("label_presets", "Presets:")
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 10
                        font.weight: 600
                        color: motionCard._hc ? "#CBD5E1" : "#64748B"
                    }

                    Flow {
                        Layout.fillWidth: true
                        spacing: 6
                        Repeater {
                            model: [
                                { v: 0.5, l: "0.5× Slower" },
                                { v: 0.75, l: "0.75×" },
                                { v: 1.0, l: "1.0× Normal" },
                                { v: 1.5, l: "1.5×" },
                                { v: 2.0, l: "2.0× Faster" }
                            ]
                            Rectangle {
                                readonly property real mult: modelData.v
                                readonly property bool selected: Math.abs(motionCard.scrollSpeed - mult) < 0.03
                                implicitWidth: pTxt.implicitWidth + 14
                                height: 22
                                radius: 11
                                color: selected ? "#0369A1" : (pMa.containsMouse ? "#1E293B" : "#141A26")
                                border.color: selected ? "#38BDF8" : (motionCard._hc ? "#475569" : "#233147")
                                border.width: 1
                                Text {
                                    id: pTxt
                                    anchors.centerIn: parent
                                    text: modelData.l
                                    font.family: "Segoe UI, sans-serif"
                                    font.pixelSize: 10
                                    font.weight: selected ? 700 : 500
                                    color: selected ? "#FFFFFF" : (motionCard._hc ? "#E2E8F0" : "#94A3B8")
                                }
                                MouseArea {
                                    id: pMa
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: if (motionCard.view.bridge) motionCard.view.bridge.scrollSpeedMultiplier = mult
                                }
                            }
                        }
                    }
                }
            }
        }

        Rectangle { Layout.fillWidth: true; height: 1; color: "#1E293B" }

        // 3. Reduced Motion
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            ColumnLayout {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                spacing: 2
                Text {
                    text: motionCard.tr("opt_reduced_motion", "Reduced Motion")
                    font.family: "Segoe UI, sans-serif"
                    font.pixelSize: 12
                    font.weight: 600
                    color: "#F1F5F9"
                }
                Text {
                    text: motionCard.tr("opt_reduced_motion_desc", "Disables decorative spring bounces, hover card lifts, and entrance slides while keeping gentle visual transitions.")
                    font.family: "Segoe UI, sans-serif"
                    font.pixelSize: 11
                    color: motionCard._hc ? "#CBD5E1" : "#94A3B8"
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }
            }
            StyledSwitch {
                id: reducedMotionSwitch
                objectName: "reducedMotionSwitch"
                checked: motionCard.reducedMotionOn || motionCard.disableAllAnimOn
                enabled: !motionCard.disableAllAnimOn
                accentColor: "#A78BFA"
                onToggled: function(v) { if (motionCard.view.bridge) motionCard.view.bridge.reducedMotion = v }
            }
        }

        // 4. Disable All Animations Completely
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: noAnimCol.implicitHeight + 20
            radius: 8
            color: motionCard.disableAllAnimOn ? "#1F190D" : "#111724"
            border.color: motionCard.disableAllAnimOn ? "#D97706" : (motionCard._hc ? "#52627A" : "#1E293B")
            border.width: motionCard._hc || motionCard.disableAllAnimOn ? 1.5 : 1

            ColumnLayout {
                id: noAnimCol
                anchors.fill: parent
                anchors.margins: 10
                spacing: 6

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    ColumnLayout {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        spacing: 2
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            Text {
                                text: motionCard.tr("opt_disable_all_animations", "Disable All Animations Completely")
                                font.family: "Segoe UI, sans-serif"
                                font.pixelSize: 12
                                font.weight: 600
                                color: "#F1F5F9"
                                elide: Text.ElideRight
                                Layout.fillWidth: true
                            }
                            Rectangle {
                                visible: motionCard.disableAllAnimOn
                                implicitHeight: 18
                                implicitWidth: zeroAnimBadge.implicitWidth + 12
                                radius: 9
                                color: "#451A03"
                                border.color: "#F59E0B"
                                border.width: 1
                                Text {
                                    id: zeroAnimBadge
                                    anchors.centerIn: parent
                                    text: "0 ms"
                                    font.family: "Cascadia Code, Consolas, monospace"
                                    font.pixelSize: 9
                                    font.bold: true
                                    color: "#FCD34D"
                                }
                            }
                        }
                        Text {
                            text: motionCard.tr(
                                "opt_disable_all_animations_desc",
                                "Turns off every UI animation across the entire app — tabs, modals, cards, zoom, scrollbars, color fades, and switches update instantaneously."
                            )
                            font.family: "Segoe UI, sans-serif"
                            font.pixelSize: 11
                            color: motionCard._hc ? "#E2E8F0" : "#94A3B8"
                            wrapMode: Text.WordWrap
                            Layout.fillWidth: true
                        }
                    }
                    StyledSwitch {
                        id: disableAllAnimationsSwitch
                        objectName: "disableAllAnimationsSwitch"
                        checked: motionCard.disableAllAnimOn
                        accentColor: "#F59E0B"
                        onToggled: function(v) { if (motionCard.view.bridge) motionCard.view.bridge.disableAllAnimations = v }
                    }
                }
            }
        }

        // 5. Disable Auto-Playing Media / Animated Previews
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            ColumnLayout {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                spacing: 2
                Text {
                    text: motionCard.tr("opt_disable_autoplay", "Disable Auto-Playing Media & Animated Previews")
                    font.family: "Segoe UI, sans-serif"
                    font.pixelSize: 12
                    font.weight: 600
                    color: "#F1F5F9"
                }
                Text {
                    text: motionCard.tr("opt_disable_autoplay_desc", "Keeps animated GIFs, WebPs, APNGs, and Lightbox videos paused until you explicitly press Play.")
                    font.family: "Segoe UI, sans-serif"
                    font.pixelSize: 11
                    color: motionCard._hc ? "#CBD5E1" : "#94A3B8"
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }
            }
            StyledSwitch {
                id: disableAutoplaySwitch
                objectName: "disableAutoplaySwitch"
                checked: motionCard.noAutoplayOn
                accentColor: "#A78BFA"
                onToggled: function(v) { if (motionCard.view.bridge) motionCard.view.bridge.disableAutoplayMedia = v }
            }
        }
    }
}
