import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../../components"

CardSection {
    id: inputAudioCard
    required property var view
    function tr(key, fallback) { return view ? view.tr(key, fallback) : (fallback !== undefined ? fallback : key) }
    Layout.fillWidth: true
    interactive: !inputAudioCard.view.isScrolling
    title: tr("section_input_sensory", "Input, Focus & Sensory Feedback")
    iconText: "⌨️"
    entranceOffsetY: inputAudioCard.view.tabEntranceOffsetY
    entranceOpacity: inputAudioCard.view.tabEntranceOpacity

    readonly property bool strongFocusOn: inputAudioCard.view.bridge ? inputAudioCard.view.bridge.strongFocusOutlines : false
    readonly property bool selectAllOn: inputAudioCard.view.bridge ? inputAudioCard.view.bridge.textFieldSelectAllOnFocus : true
    readonly property bool tooltipsOn: inputAudioCard.view.bridge ? inputAudioCard.view.bridge.tooltipsEnabled : true
    readonly property int tipDelayVal: inputAudioCard.view.bridge ? inputAudioCard.view.bridge.tooltipDelayMs : 450
    readonly property bool confirmDestructiveOn: inputAudioCard.view.bridge ? inputAudioCard.view.bridge.confirmDestructiveActions : true
    readonly property bool visualBannerOn: inputAudioCard.view.bridge ? inputAudioCard.view.bridge.visualCompletionBanner : true
    readonly property bool muteAllOn: inputAudioCard.view.bridge ? inputAudioCard.view.bridge.muteAllSounds : false
    readonly property bool instantPrivacyOn: inputAudioCard.view.bridge ? inputAudioCard.view.bridge.disablePrivacyBlurAnim : false

    ColumnLayout {
        width: parent.width
        spacing: 11

        // 1. Stronger Keyboard Focus Outlines
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            ColumnLayout {
                Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 2
                Text { text: inputAudioCard.tr("opt_strong_focus", "Stronger Keyboard Focus Outlines"); font.family: "Segoe UI, sans-serif"; font.pixelSize: 12; font.weight: 600; color: "#F1F5F9" }
                Text { text: inputAudioCard.tr("opt_strong_focus_desc", "Draws a bold, high-visibility focus ring around buttons, switches, dropdowns, and fields when navigating by keyboard."); font.family: "Segoe UI, sans-serif"; font.pixelSize: 11; color: "#94A3B8"; wrapMode: Text.WordWrap; Layout.fillWidth: true }
            }
            StyledSwitch {
                id: strongFocusSwitch
                objectName: "strongFocusSwitch"
                checked: inputAudioCard.strongFocusOn
                accentColor: "#38BDF8"
                onToggled: function(v) { if (inputAudioCard.view.bridge) inputAudioCard.view.bridge.strongFocusOutlines = v }
            }
        }

        // 2. Click-to-Select-All on Text Fields
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            ColumnLayout {
                Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 2
                Text { text: inputAudioCard.tr("opt_select_all_focus", "Select All Text on First Click (Browser-Bar Style)"); font.family: "Segoe UI, sans-serif"; font.pixelSize: 12; font.weight: 600; color: "#F1F5F9" }
                Text { text: inputAudioCard.tr("opt_select_all_focus_desc", "Clicking an unfocused single-line text box highlights all text for quick replacement. Turn off to place the cursor directly where you clicked."); font.family: "Segoe UI, sans-serif"; font.pixelSize: 11; color: "#94A3B8"; wrapMode: Text.WordWrap; Layout.fillWidth: true }
            }
            StyledSwitch {
                id: selectAllOnFocusSwitch
                objectName: "selectAllOnFocusSwitch"
                checked: inputAudioCard.selectAllOn
                accentColor: "#38BDF8"
                onToggled: function(v) { if (inputAudioCard.view.bridge) inputAudioCard.view.bridge.textFieldSelectAllOnFocus = v }
            }
        }

        // 3. Hover Tooltips & Delay
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            ColumnLayout {
                Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 2
                Text { text: inputAudioCard.tr("opt_tooltips_enabled", "Show Hover Tooltips"); font.family: "Segoe UI, sans-serif"; font.pixelSize: 12; font.weight: 600; color: "#F1F5F9" }
                Text { text: inputAudioCard.tr("opt_tooltips_desc", "Control whether helper tooltips pop up when hovering controls and how long to wait before showing them."); font.family: "Segoe UI, sans-serif"; font.pixelSize: 11; color: "#94A3B8"; wrapMode: Text.WordWrap; Layout.fillWidth: true }
            }
            StyledSwitch {
                id: tooltipsEnabledSwitch
                objectName: "tooltipsEnabledSwitch"
                checked: inputAudioCard.tooltipsOn
                accentColor: "#38BDF8"
                onToggled: function(v) { if (inputAudioCard.view.bridge) inputAudioCard.view.bridge.tooltipsEnabled = v }
            }
        }

        RowLayout {
            visible: inputAudioCard.tooltipsOn
            Layout.fillWidth: true
            Layout.leftMargin: 12
            spacing: 10
            Text {
                text: inputAudioCard.tr("opt_tooltip_delay", "Tooltip Hover Delay:")
                font.family: "Segoe UI, sans-serif"
                font.pixelSize: 11
                color: "#94A3B8"
            }
            StyledComboBox {
                id: tooltipDelayCombo
                objectName: "tooltipDelayCombo"
                implicitWidth: 185
                model: [
                    { text: inputAudioCard.tr("tip_delay_0", "Instant (0 ms)"), value: 0 },
                    { text: inputAudioCard.tr("tip_delay_200", "Fast (200 ms)"), value: 200 },
                    { text: inputAudioCard.tr("tip_delay_450", "Default (450 ms)"), value: 450 },
                    { text: inputAudioCard.tr("tip_delay_900", "Slow (900 ms)"), value: 900 },
                    { text: inputAudioCard.tr("tip_delay_1500", "Very Slow (1500 ms)"), value: 1500 }
                ]
                value: inputAudioCard.tipDelayVal
                onValuePicked: function(v) { if (inputAudioCard.view.bridge) inputAudioCard.view.bridge.tooltipDelayMs = Number(v) }
            }
            Item { Layout.fillWidth: true }
        }

        // 4. Confirm Before Destructive Actions
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            ColumnLayout {
                Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 2
                Text { text: inputAudioCard.tr("opt_confirm_destructive", "Require Second Click for Destructive Actions"); font.family: "Segoe UI, sans-serif"; font.pixelSize: 12; font.weight: 600; color: "#F1F5F9" }
                Text { text: inputAudioCard.tr("opt_confirm_destructive_desc", "Prevents accidental single-click clears on the Queue and Download History by requiring a confirming second click."); font.family: "Segoe UI, sans-serif"; font.pixelSize: 11; color: "#94A3B8"; wrapMode: Text.WordWrap; Layout.fillWidth: true }
            }
            StyledSwitch {
                id: confirmDestructiveSwitch
                objectName: "confirmDestructiveSwitch"
                checked: inputAudioCard.confirmDestructiveOn
                accentColor: "#F59E0B"
                onToggled: function(v) { if (inputAudioCard.view.bridge) inputAudioCard.view.bridge.confirmDestructiveActions = v }
            }
        }

        Rectangle { Layout.fillWidth: true; height: 1; color: "#1E293B" }

        // 5. Visual Completion Banner
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            ColumnLayout {
                Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 2
                Text { text: inputAudioCard.tr("opt_visual_completion", "Show Visual Banner on Download Completion"); font.family: "Segoe UI, sans-serif"; font.pixelSize: 12; font.weight: 600; color: "#F1F5F9" }
                Text { text: inputAudioCard.tr("opt_visual_completion_desc", "Displays an on-screen toast notification when downloads finish — ideal as a silent alternative to completion chimes."); font.family: "Segoe UI, sans-serif"; font.pixelSize: 11; color: "#94A3B8"; wrapMode: Text.WordWrap; Layout.fillWidth: true }
            }
            StyledSwitch {
                id: visualCompletionBannerSwitch
                objectName: "visualCompletionBannerSwitch"
                checked: inputAudioCard.visualBannerOn
                accentColor: "#10B981"
                onToggled: function(v) { if (inputAudioCard.view.bridge) inputAudioCard.view.bridge.visualCompletionBanner = v }
            }
        }

        // 6. Mute All App Sounds
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            ColumnLayout {
                Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 2
                Text { text: inputAudioCard.tr("opt_mute_all_sounds", "Mute All App Sounds Globally"); font.family: "Segoe UI, sans-serif"; font.pixelSize: 12; font.weight: 600; color: "#F1F5F9" }
                Text { text: inputAudioCard.tr("opt_mute_all_sounds_desc", "Silences download completion chimes and opens the media lightbox muted by default."); font.family: "Segoe UI, sans-serif"; font.pixelSize: 11; color: "#94A3B8"; wrapMode: Text.WordWrap; Layout.fillWidth: true }
            }
            StyledSwitch {
                id: muteAllSoundsSwitch
                objectName: "muteAllSoundsSwitch"
                checked: inputAudioCard.muteAllOn
                accentColor: "#EF4444"
                onToggled: function(v) { if (inputAudioCard.view.bridge) inputAudioCard.view.bridge.muteAllSounds = v }
            }
        }

        // 7. Instant Privacy Shield (Disable Blur Animations)
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            ColumnLayout {
                Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 2
                Text { text: inputAudioCard.tr("opt_instant_privacy", "Instant Privacy Shield (Disable Blur Animations)"); font.family: "Segoe UI, sans-serif"; font.pixelSize: 12; font.weight: 600; color: "#F1F5F9" }
                Text { text: inputAudioCard.tr("opt_instant_privacy_desc", "Snaps the Privacy Shield overlay on and off instantaneously without fade or blur transitions."); font.family: "Segoe UI, sans-serif"; font.pixelSize: 11; color: "#94A3B8"; wrapMode: Text.WordWrap; Layout.fillWidth: true }
            }
            StyledSwitch {
                id: disablePrivacyBlurSwitch
                objectName: "disablePrivacyBlurSwitch"
                checked: inputAudioCard.instantPrivacyOn
                accentColor: "#A78BFA"
                onToggled: function(v) { if (inputAudioCard.view.bridge) inputAudioCard.view.bridge.disablePrivacyBlurAnim = v }
            }
        }

        Rectangle { Layout.fillWidth: true; height: 1; color: "#1E293B" }

        // Reset Accessibility Defaults button
        RowLayout {
            Layout.fillWidth: true
            Item { Layout.fillWidth: true }
            StyledButton {
                id: resetAccessibilityBtn
                objectName: "resetAccessibilityBtn"
                text: inputAudioCard.tr("btn_reset_accessibility", "Reset Accessibility Defaults")
                iconText: "↺"
                variant: "outline"
                implicitHeight: 30
                onClicked: if (inputAudioCard.view.bridge) inputAudioCard.view.bridge.resetAccessibilityDefaults()
            }
        }
    }
}
