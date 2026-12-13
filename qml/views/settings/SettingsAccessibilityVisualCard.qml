import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../../components"
import "../../components/A11yPalette.js" as A11yPalette

CardSection {
    id: visualCard
    required property var view
    function tr(key, fallback) { return view ? view.tr(key, fallback) : (fallback !== undefined ? fallback : key) }
    Layout.fillWidth: true
    interactive: !visualCard.view.isScrolling
    title: tr("section_visual_readability", "Visual & Readability")
    iconText: "👁️"
    entranceOffsetY: visualCard.view.tabEntranceOffsetY
    entranceOpacity: visualCard.view.tabEntranceOpacity

    readonly property bool highContrastOn: visualCard.view.bridge ? visualCard.view.bridge.highContrastMode : false
    readonly property real fontScaleVal: visualCard.view.bridge ? visualCard.view.bridge.fontScale : 1.0
    readonly property int consoleFontPx: visualCard.view.bridge ? visualCard.view.bridge.consoleFontSize : 11
    readonly property bool consoleCompactOn: visualCard.view.bridge ? visualCard.view.bridge.consoleCompactPrefixes : false
    readonly property string cbMode: visualCard.view.bridge ? visualCard.view.bridge.colorBlindMode : "none"
    readonly property bool alwaysScrollbarsOn: visualCard.view.bridge ? visualCard.view.bridge.alwaysShowScrollbars : false

    ColumnLayout {
        width: parent.width
        spacing: 12

        // 1. High-Contrast Mode
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            ColumnLayout {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                spacing: 2
                Text {
                    text: visualCard.tr("opt_high_contrast", "High-Contrast Mode")
                    font.family: "Segoe UI, sans-serif"
                    font.pixelSize: 12
                    font.weight: 600
                    color: "#F1F5F9"
                }
                Text {
                    text: visualCard.tr("opt_high_contrast_desc", "Brightens muted text, strengthens card and input borders, and increases contrast across controls.")
                    font.family: "Segoe UI, sans-serif"
                    font.pixelSize: 11
                    color: visualCard.highContrastOn ? "#CBD5E1" : "#94A3B8"
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }
            }
            StyledSwitch {
                id: highContrastSwitch
                objectName: "highContrastSwitch"
                checked: visualCard.highContrastOn
                accentColor: "#FACC15"
                onToggled: function(v) { if (visualCard.view.bridge) visualCard.view.bridge.highContrastMode = v }
            }
        }

        // 2. Always-Visible Scrollbars
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            ColumnLayout {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                spacing: 2
                Text {
                    text: visualCard.tr("opt_always_scrollbars", "Always-Visible Scrollbars")
                    font.family: "Segoe UI, sans-serif"
                    font.pixelSize: 12
                    font.weight: 600
                    color: "#F1F5F9"
                }
                Text {
                    text: visualCard.tr("opt_always_scrollbars_desc", "Keeps scrollbars permanently visible and slightly wider (9px) instead of auto-fading when idle.")
                    font.family: "Segoe UI, sans-serif"
                    font.pixelSize: 11
                    color: visualCard.highContrastOn ? "#CBD5E1" : "#94A3B8"
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }
            }
            StyledSwitch {
                id: alwaysShowScrollbarsSwitch
                objectName: "alwaysShowScrollbarsSwitch"
                checked: visualCard.alwaysScrollbarsOn
                accentColor: "#38BDF8"
                onToggled: function(v) { if (visualCard.view.bridge) visualCard.view.bridge.alwaysShowScrollbars = v }
            }
        }

        // 3. Redesigned Live UI Text Size Multiplier Bar
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: fontScaleBox.implicitHeight + 22
            radius: 8
            color: "#111724"
            border.color: visualCard.highContrastOn ? "#52627A" : "#1E293B"
            border.width: visualCard.highContrastOn ? 1.5 : 1

            ColumnLayout {
                id: fontScaleBox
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
                            text: visualCard.tr("opt_font_scale", "Live UI Text Size Multiplier")
                            font.family: "Segoe UI, sans-serif"
                            font.pixelSize: 12
                            font.weight: 600
                            color: "#F1F5F9"
                            elide: Text.ElideRight
                            Layout.fillWidth: true
                        }
                        Text {
                            text: visualCard.tr("opt_font_scale_desc", "Scales text across buttons, cards, inputs, and checkboxes immediately without restarting.")
                            font.family: "Segoe UI, sans-serif"
                            font.pixelSize: 10
                            color: visualCard.highContrastOn ? "#CBD5E1" : "#64748B"
                            wrapMode: Text.WordWrap
                            Layout.fillWidth: true
                        }
                    }

                    Rectangle {
                        implicitWidth: Math.max(54, fontChipTxt.implicitWidth + 16)
                        height: 24
                        radius: 12
                        color: "#0C1828"
                        border.color: "#0284C7"
                        border.width: 1
                        Text {
                            id: fontChipTxt
                            anchors.centerIn: parent
                            text: Math.round(visualCard.fontScaleVal * 100) + "%"
                            font.family: "Cascadia Code, Consolas, monospace"
                            font.pixelSize: 11
                            font.weight: 700
                            color: "#38BDF8"
                        }
                    }

                    Rectangle {
                        visible: Math.round(visualCard.fontScaleVal * 100) !== 100
                        height: 24
                        implicitWidth: resetFontTxt.implicitWidth + 14
                        radius: 6
                        color: resetFontMa.containsMouse ? "#1E293B" : "#141A26"
                        border.color: "#2D3B52"
                        border.width: 1
                        Text {
                            id: resetFontTxt
                            anchors.centerIn: parent
                            text: "↺ 100%"
                            font.pixelSize: 10
                            font.weight: 600
                            color: "#CBD5E1"
                        }
                        MouseArea {
                            id: resetFontMa
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: if (visualCard.view.bridge) visualCard.view.bridge.fontScale = 1.0
                        }
                    }
                }

                // Step buttons + StyledSlider bar
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8

                    StyledButton {
                        text: "A−"
                        variant: "outline"
                        implicitWidth: 34
                        implicitHeight: 26
                        tooltip: visualCard.tr("tip_font_smaller", "Decrease text size by 5%")
                        onClicked: if (visualCard.view.bridge) visualCard.view.bridge.fontScale = Math.max(0.9, Math.round((visualCard.fontScaleVal - 0.05) * 100) / 100.0)
                    }

                    StyledSlider {
                        id: fontScaleSlider
                        objectName: "fontScaleSlider"
                        Layout.fillWidth: true
                        from: 90
                        to: 140
                        stepSize: 5
                        tickCount: 6
                        accentColor: "#38BDF8"
                        value: Math.round(visualCard.fontScaleVal * 100)
                        Binding {
                            target: fontScaleSlider
                            property: "value"
                            value: Math.round(visualCard.fontScaleVal * 100)
                            when: !fontScaleSlider.pressed
                        }
                        onMoved: if (visualCard.view.bridge) visualCard.view.bridge.fontScale = Math.round(value) / 100.0
                    }

                    StyledButton {
                        text: "A+"
                        variant: "outline"
                        implicitWidth: 34
                        implicitHeight: 26
                        tooltip: visualCard.tr("tip_font_larger", "Increase text size by 5%")
                        onClicked: if (visualCard.view.bridge) visualCard.view.bridge.fontScale = Math.min(1.4, Math.round((visualCard.fontScaleVal + 0.05) * 100) / 100.0)
                    }
                }

                // Preset pills
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    Text {
                        text: visualCard.tr("label_presets", "Presets:")
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 10
                        font.weight: 600
                        color: visualCard.highContrastOn ? "#CBD5E1" : "#64748B"
                    }
                    Flow {
                        Layout.fillWidth: true
                        spacing: 6
                        Repeater {
                            model: [90, 100, 110, 125, 140]
                            Rectangle {
                                readonly property int pct: modelData
                                readonly property bool selected: Math.round(visualCard.fontScaleVal * 100) === pct
                                implicitWidth: fTxt.implicitWidth + 14
                                height: 22
                                radius: 11
                                color: selected ? "#0369A1" : (fMa.containsMouse ? "#1E293B" : "#141A26")
                                border.color: selected ? "#38BDF8" : (visualCard.highContrastOn ? "#475569" : "#233147")
                                border.width: 1
                                Text {
                                    id: fTxt
                                    anchors.centerIn: parent
                                    text: pct + "%"
                                    font.family: "Segoe UI, sans-serif"
                                    font.pixelSize: 10
                                    font.weight: selected ? 700 : 500
                                    color: selected ? "#FFFFFF" : (visualCard.highContrastOn ? "#E2E8F0" : "#94A3B8")
                                }
                                MouseArea {
                                    id: fMa
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: if (visualCard.view.bridge) visualCard.view.bridge.fontScale = pct / 100.0
                                }
                            }
                        }
                    }
                }

                // Live readable sample strip
                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: sampleUiTxt.implicitHeight + 12
                    radius: 6
                    color: "#0B111E"
                    border.color: "#1C283B"
                    border.width: 1
                    Text {
                        id: sampleUiTxt
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.verticalCenter: parent.verticalCenter
                        anchors.leftMargin: 10
                        anchors.rightMargin: 10
                        text: visualCard.tr("preview_ui_text_sample", "Preview: Buttons, checkboxes, and labels at ") + Math.round(visualCard.fontScaleVal * 100) + "%"
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: Math.round(12 * visualCard.fontScaleVal)
                        color: "#E2E8F0"
                        elide: Text.ElideRight
                    }
                }
            }
        }

        // 4. Redesigned Console / Live Log Readability Bar
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: consoleFontBox.implicitHeight + 22
            radius: 8
            color: "#111724"
            border.color: visualCard.highContrastOn ? "#52627A" : "#1E293B"
            border.width: visualCard.highContrastOn ? 1.5 : 1

            ColumnLayout {
                id: consoleFontBox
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
                            text: visualCard.tr("opt_console_font_size", "Console / Live Log Font Size")
                            font.family: "Segoe UI, sans-serif"
                            font.pixelSize: 12
                            font.weight: 600
                            color: "#F1F5F9"
                            elide: Text.ElideRight
                            Layout.fillWidth: true
                        }
                        Text {
                            text: visualCard.tr("opt_console_font_desc", "Adjust monospace log readability in the live console drawer (9px – 18px).")
                            font.family: "Segoe UI, sans-serif"
                            font.pixelSize: 10
                            color: visualCard.highContrastOn ? "#CBD5E1" : "#64748B"
                            wrapMode: Text.WordWrap
                            Layout.fillWidth: true
                        }
                    }

                    Rectangle {
                        implicitWidth: Math.max(54, conChipTxt.implicitWidth + 16)
                        height: 24
                        radius: 12
                        color: "#091F1E"
                        border.color: "#0F766E"
                        border.width: 1
                        Text {
                            id: conChipTxt
                            anchors.centerIn: parent
                            text: visualCard.consoleFontPx + " px"
                            font.family: "Cascadia Code, Consolas, monospace"
                            font.pixelSize: 11
                            font.weight: 700
                            color: "#2DD4BF"
                        }
                    }

                    Rectangle {
                        visible: visualCard.consoleFontPx !== 11
                        height: 24
                        implicitWidth: resetConTxt.implicitWidth + 14
                        radius: 6
                        color: resetConMa.containsMouse ? "#1E293B" : "#141A26"
                        border.color: "#2D3B52"
                        border.width: 1
                        Text {
                            id: resetConTxt
                            anchors.centerIn: parent
                            text: "↺ 11px"
                            font.pixelSize: 10
                            font.weight: 600
                            color: "#CBD5E1"
                        }
                        MouseArea {
                            id: resetConMa
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: if (visualCard.view.bridge) visualCard.view.bridge.consoleFontSize = 11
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
                        tooltip: visualCard.tr("tip_console_smaller", "Decrease console font size by 1 px")
                        onClicked: if (visualCard.view.bridge) visualCard.view.bridge.consoleFontSize = Math.max(9, visualCard.consoleFontPx - 1)
                    }

                    StyledSlider {
                        id: consoleFontSlider
                        objectName: "consoleFontSlider"
                        Layout.fillWidth: true
                        from: 9
                        to: 18
                        stepSize: 1
                        tickCount: 10
                        accentColor: "#2DD4BF"
                        value: visualCard.consoleFontPx
                        Binding {
                            target: consoleFontSlider
                            property: "value"
                            value: visualCard.consoleFontPx
                            when: !consoleFontSlider.pressed
                        }
                        onMoved: if (visualCard.view.bridge) visualCard.view.bridge.consoleFontSize = Math.round(value)
                    }

                    StyledButton {
                        text: "+"
                        variant: "outline"
                        implicitWidth: 28
                        implicitHeight: 26
                        tooltip: visualCard.tr("tip_console_larger", "Increase console font size by 1 px")
                        onClicked: if (visualCard.view.bridge) visualCard.view.bridge.consoleFontSize = Math.min(18, visualCard.consoleFontPx + 1)
                    }
                }

                // Quick console font presets
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    Text {
                        text: visualCard.tr("label_presets", "Presets:")
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 10
                        font.weight: 600
                        color: visualCard.highContrastOn ? "#CBD5E1" : "#64748B"
                    }
                    Flow {
                        Layout.fillWidth: true
                        spacing: 6
                        Repeater {
                            model: [10, 11, 13, 15, 18]
                            Rectangle {
                                readonly property int px: modelData
                                readonly property bool selected: visualCard.consoleFontPx === px
                                implicitWidth: cTxt.implicitWidth + 14
                                height: 22
                                radius: 11
                                color: selected ? "#0F766E" : (cMa.containsMouse ? "#1E293B" : "#141A26")
                                border.color: selected ? "#2DD4BF" : (visualCard.highContrastOn ? "#475569" : "#233147")
                                border.width: 1
                                Text {
                                    id: cTxt
                                    anchors.centerIn: parent
                                    text: px + "px"
                                    font.family: "Cascadia Code, Consolas, monospace"
                                    font.pixelSize: 10
                                    font.weight: selected ? 700 : 500
                                    color: selected ? "#FFFFFF" : (visualCard.highContrastOn ? "#E2E8F0" : "#94A3B8")
                                }
                                MouseArea {
                                    id: cMa
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: if (visualCard.view.bridge) visualCard.view.bridge.consoleFontSize = px
                                }
                            }
                        }
                    }
                }

                // Live mini console preview
                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: conPrevRow.implicitHeight + 12
                    radius: 6
                    color: "#0B0D12"
                    border.color: "#1E293B"
                    border.width: 1

                    RowLayout {
                        id: conPrevRow
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.verticalCenter: parent.verticalCenter
                        anchors.leftMargin: 10
                        anchors.rightMargin: 10
                        spacing: 6

                        Text {
                            visible: !visualCard.consoleCompactOn
                            text: "18:30:00"
                            font.family: "Cascadia Code, Consolas, monospace"
                            font.pixelSize: Math.max(8, visualCard.consoleFontPx - 1)
                            color: visualCard.highContrastOn ? "#CBD5E1" : "#64748B"
                        }
                        Text {
                            text: "✓"
                            font.pixelSize: Math.max(9, visualCard.consoleFontPx - 1)
                            font.bold: true
                            color: A11yPalette.statusColor("success", visualCard.cbMode)
                        }
                        Text {
                            Layout.fillWidth: true
                            text: "Saved DemoCreator — 12 files downloaded"
                            font.family: "Cascadia Code, Consolas, monospace"
                            font.pixelSize: visualCard.consoleFontPx
                            color: visualCard.highContrastOn ? "#FFFFFF" : "#CBD5E1"
                            elide: Text.ElideRight
                        }
                    }
                }

                StyledCheckBox {
                    id: consoleCompactCheck
                    objectName: "consoleCompactCheck"
                    text: visualCard.tr("opt_console_compact", "Hide timestamps in live console for cleaner scanning")
                    checked: visualCard.consoleCompactOn
                    onCheckedChanged: if (visualCard.view.bridge) visualCard.view.bridge.consoleCompactPrefixes = checked
                }
            }
        }

        Rectangle { Layout.fillWidth: true; height: 1; color: "#1E293B" }

        // 5. Color-Blind Safe Palette & Status Indicators
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 8

            RowLayout {
                Layout.fillWidth: true
                spacing: 10

                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    spacing: 2
                    Text {
                        text: visualCard.tr("opt_color_blind_mode", "Color-Blind Safe Status Palette:")
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 12
                        font.weight: 600
                        color: "#F1F5F9"
                    }
                    Text {
                        text: visualCard.tr("opt_color_blind_desc", "Switches success, warning, and error colors to high-distinction palettes paired with explicit status symbols (✓ / » / ✕).")
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 11
                        color: visualCard.highContrastOn ? "#CBD5E1" : "#94A3B8"
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }
                }

                StyledComboBox {
                    id: colorBlindModeCombo
                    objectName: "colorBlindModeCombo"
                    implicitWidth: 220
                    model: [
                        { text: visualCard.tr("cb_none", "Standard Palette"), value: "none" },
                        { text: visualCard.tr("cb_deut", "Deuteranopia (Red-Green)"), value: "deuteranopia" },
                        { text: visualCard.tr("cb_prot", "Protanopia (Red-Green)"), value: "protanopia" },
                        { text: visualCard.tr("cb_trit", "Tritanopia (Blue-Yellow)"), value: "tritanopia" }
                    ]
                    value: visualCard.cbMode
                    onValuePicked: function(v) { if (visualCard.view.bridge) visualCard.view.bridge.colorBlindMode = String(v) }
                }
            }

            // Live status preview strip
            Flow {
                Layout.fillWidth: true
                spacing: 6
                Repeater {
                    model: [
                        { status: "completed", kind: "success", label: "COMPLETED" },
                        { status: "skipped", kind: "warningBg", label: "SKIPPED" },
                        { status: "failed", kind: "danger", label: "FAILED" }
                    ]
                    Rectangle {
                        implicitWidth: pvLbl.implicitWidth + 14
                        implicitHeight: 20
                        radius: 4
                        color: A11yPalette.statusColor(modelData.kind, visualCard.cbMode)
                        Text {
                            id: pvLbl
                            anchors.centerIn: parent
                            text: A11yPalette.statusGlyph(modelData.status, false) + " " + modelData.label
                            font.family: "Segoe UI, sans-serif"
                            font.pixelSize: 9
                            font.bold: true
                            color: "#FFFFFF"
                        }
                    }
                }
            }
        }
    }
}
