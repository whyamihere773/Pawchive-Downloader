import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// ── Update dialog ────────────────────────────────────────────────────────────
// Shows what's new and hands over to the updater, which installs the update after the app
// has closed. Weight-based motion: the card settles heavily, chips and buttons are light.
Rectangle {
    id: root
    anchors.fill: parent
    z: 1100
    color: "#CC07090E"

    property var updater: null
    property bool isOpen: false
    property bool confirmStop: false       // second click needed while downloads are running
    property bool proxyPanelOpen: false

    readonly property bool hasUpdate: !!updater && updater.updateAvailable
    readonly property bool checking: !!updater && updater.isChecking
    readonly property bool canSelfUpdate: !updater || updater.canSelfUpdate
    readonly property string activeProxy: updater ? (updater.updaterProxy || "") : ""
    readonly property bool hasCheckError: !!updater && updater.statusMessage && updater.statusMessage.indexOf("Couldn't check") >= 0
    readonly property bool downloadsRunning: (typeof appBridge !== "undefined") && !!appBridge && appBridge.isDownloading
    readonly property string ff: Qt.platform.os === "windows" ? "Segoe UI" : ""

    opacity: isOpen ? 1 : 0
    visible: opacity > 0.005
    enabled: isOpen
    Behavior on opacity { NumberAnimation { duration: 200; easing.type: Easing.OutCubic } }
    onIsOpenChanged: {
        if (!isOpen) {
            confirmStop = false
        } else {
            updProxyInput.text = root.activeProxy
            if (root.hasCheckError) root.proxyPanelOpen = true
        }
    }
    onHasCheckErrorChanged: if (hasCheckError && isOpen) proxyPanelOpen = true
    onActiveProxyChanged: if (!updProxyInput.activeFocus) updProxyInput.text = activeProxy

    // Swallow clicks, hover and the wheel; clicking outside closes
    MouseArea {
        anchors.fill: parent
        hoverEnabled: true
        onClicked: root.isOpen = false
        onWheel: (wheel) => wheel.accepted = true
    }

    component Chip: Rectangle {
        property string label: ""
        property color tint: "#94A3B8"
        implicitWidth: chipText.implicitWidth + 16
        implicitHeight: 24
        radius: 5
        color: Qt.rgba(tint.r, tint.g, tint.b, 0.1)
        border.color: Qt.rgba(tint.r, tint.g, tint.b, 0.3)
        Text {
            id: chipText
            anchors.centerIn: parent
            text: parent.label
            font.family: "Cascadia Code, Consolas, monospace"; font.pixelSize: 12; font.weight: Font.Medium
            color: parent.tint
        }
    }

    component Btn: Rectangle {
        id: b
        property string label: ""
        property bool primary: false
        property bool warn: false
        signal clicked()
        // Same look and spring as StyledButton
        implicitWidth: Math.max(80, bt.implicitWidth + 24)
        implicitHeight: 34
        radius: 8
        color: primary ? (warn ? (bm.pressed ? "#B45309" : (bm.containsMouse ? "#D97706" : "#F59E0B"))
                               : (bm.pressed ? "#0284C7" : (bm.containsMouse ? "#0EA5E9" : "#38BDF8")))
                       : (bm.pressed ? "#1E222A" : (bm.containsMouse ? "#2C3340" : "#222732"))
        border.color: primary ? (warn ? "#F59E0B" : "#38BDF8") : (bm.containsMouse ? "#475569" : "#333A48")
        Behavior on color { ColorAnimation { duration: 160; easing.type: Easing.OutCubic } }
        scale: bm.pressed ? 0.945 : (bm.containsMouse ? 1.025 : 1.0)
        Behavior on scale { SpringAnimation { spring: 5.2; damping: 0.35; mass: 0.75; epsilon: 0.005 } }
        Text {
            id: bt
            anchors.centerIn: parent
            text: b.label
            font.family: root.ff; font.pixelSize: 12; font.weight: Font.Medium
            color: b.primary ? "#0F172A" : "#E2E8F0"
        }
        MouseArea { id: bm; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: b.clicked() }
    }

    Rectangle {
        id: card
        anchors.centerIn: parent
        width: Math.min(root.width - 40, 560)
        height: Math.min(root.height - 40, body.implicitHeight + 44)
        radius: 16
        color: "#131722"
        border.color: "#2D3748"
        border.width: 1.5
        clip: true
        // heavy card: drops in and settles
        property real drop: root.isOpen ? 1 : 0
        Behavior on drop { SpringAnimation { spring: 3.4; damping: 0.36; mass: 1.6; epsilon: 0.002 } }
        scale: 0.9 + 0.1 * drop
        transform: Translate { y: (1 - card.drop) * 24 }
        MouseArea { anchors.fill: parent }   // clicks inside don't close it

        ColumnLayout {
            id: body
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: 22
            spacing: 16

            // Header
            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                // Same flat icon circle as the app's other dialogs
                Rectangle {
                    width: 44; height: 44; radius: 22
                    color: "#1E293B"
                    border.color: root.hasCheckError ? "#F59E0B" : (root.hasUpdate ? "#38BDF8" : "#34D399")
                    border.width: 1.5
                    Behavior on border.color { ColorAnimation { duration: 200 } }
                    Text {
                        anchors.centerIn: parent
                        text: root.hasCheckError ? "!" : (root.hasUpdate ? "↑" : "✓")
                        font.pixelSize: 19; font.bold: true
                        color: root.hasCheckError ? "#F59E0B" : (root.hasUpdate ? "#38BDF8" : "#34D399")
                    }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Text {
                        Layout.fillWidth: true
                        text: root.checking
                            ? "Checking for updates…"
                            : (root.hasCheckError
                                ? "Couldn't check for updates"
                                : (root.hasUpdate ? "An update is ready" : "Pawchive is up to date"))
                        elide: Text.ElideRight
                        font.family: root.ff; font.pixelSize: 18; font.weight: Font.Bold; color: "#F8FAFC"
                    }
                    Text {
                        Layout.fillWidth: true
                        text: root.updater ? root.updater.statusMessage : ""
                        visible: text.length > 0 && !root.checking
                        wrapMode: Text.WordWrap
                        maximumLineCount: 3
                        elide: Text.ElideRight
                        font.family: root.ff; font.pixelSize: 12
                        color: root.hasCheckError ? "#FCD34D" : "#94A3B8"
                    }
                }
                Rectangle {
                    width: 28; height: 28; radius: 14
                    color: xm.containsMouse ? "#2A3346" : "transparent"
                    Text { anchors.centerIn: parent; text: "×"; font.pixelSize: 18; color: "#94A3B8" }
                    MouseArea { id: xm; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: root.isOpen = false }
                }
            }

            // Checking shimmer
            Rectangle {
                Layout.fillWidth: true
                height: 4; radius: 2
                color: "#161B26"
                visible: root.checking
                clip: true
                Rectangle {
                    id: shim
                    width: parent.width * 0.3; height: parent.height; radius: 2
                    color: "#38BDF8"
                    SequentialAnimation on x {
                        running: root.checking; loops: Animation.Infinite
                        NumberAnimation { from: -shim.width; to: shim.parent.width; duration: 1200; easing.type: Easing.InOutQuad }
                    }
                }
            }

            // What you're running: version + edition (Windows build, Linux build or source code)
            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 40
                visible: !!root.updater
                radius: 10
                color: "#0D1119"
                border.color: "#1F2836"
                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 14
                    anchors.rightMargin: 14
                    spacing: 8
                    Text {
                        text: "You're using"
                        font.family: root.ff; font.pixelSize: 12; color: "#64748B"
                    }
                    Text {
                        text: root.updater ? root.updater.currentVersion : ""
                        font.family: "Cascadia Code, Consolas, monospace"; font.pixelSize: 12; color: "#E2E8F0"
                    }
                    Item { Layout.fillWidth: true }
                    Rectangle {
                        Layout.preferredHeight: 22
                        Layout.preferredWidth: editionLabel.implicitWidth + 16
                        radius: 5
                        color: "#161E2E"
                        border.color: "#1E293B"
                        Text {
                            id: editionLabel
                            anchors.centerIn: parent
                            text: root.updater ? root.updater.edition : ""
                            font.family: root.ff; font.pixelSize: 11; font.weight: Font.Medium
                            color: "#A78BFA"
                        }
                    }
                    // Toggleable Updater Proxy pill
                    Rectangle {
                        objectName: "updateModalProxyToggle"
                        Layout.preferredHeight: 22
                        Layout.preferredWidth: proxyChipRow.implicitWidth + 14
                        radius: 5
                        color: root.activeProxy.length > 0 ? "#0B251D" : (pmToggleMouse.containsMouse ? "#1D283A" : "#151D2B")
                        border.color: root.proxyPanelOpen ? "#38BDF8" : (root.activeProxy.length > 0 ? "#10B981" : "#26334D")
                        border.width: 1
                        scale: pmToggleMouse.pressed ? 0.94 : (pmToggleMouse.containsMouse ? 1.04 : 1.0)
                        Behavior on scale { SpringAnimation { spring: 4.8; damping: 0.34; mass: 0.75; epsilon: 0.005 } }
                        Behavior on color { ColorAnimation { duration: 140 } }
                        Row {
                            id: proxyChipRow
                            anchors.centerIn: parent
                            spacing: 4
                            Text { text: "🌐"; font.pixelSize: 10; anchors.verticalCenter: parent.verticalCenter }
                            Text {
                                text: root.activeProxy === "direct"
                                    ? "Direct"
                                    : (root.activeProxy.length > 0 ? "Proxy On" : "Proxy")
                                font.family: root.ff; font.pixelSize: 10; font.weight: Font.DemiBold
                                color: root.activeProxy.length > 0 ? "#6EE7B7" : "#94A3B8"
                                anchors.verticalCenter: parent.verticalCenter
                            }
                        }
                        MouseArea {
                            id: pmToggleMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            ToolTip.visible: containsMouse
                            ToolTip.delay: 250
                            ToolTip.text: root.activeProxy.length > 0
                                ? ("Updater proxy active: " + root.activeProxy + " (click to edit)")
                                : "Configure an HTTP / HTTPS / SOCKS5 proxy or local port (e.g. 7890) for updates"
                            onClicked: root.proxyPanelOpen = !root.proxyPanelOpen
                        }
                    }
                }
            }

            // Spring-animated Updater Proxy Bar (accepts bare port like 7890 or full URL)
            Rectangle {
                id: proxyBar
                Layout.fillWidth: true
                Layout.preferredHeight: root.proxyPanelOpen ? (proxyBarCol.implicitHeight + 20) : 0
                visible: opacity > 0.01
                opacity: root.proxyPanelOpen ? 1.0 : 0.0
                clip: true
                radius: 10
                color: "#0D1320"
                border.color: updProxyInput.activeFocus ? "#38BDF8" : "#24324A"
                border.width: 1

                Behavior on Layout.preferredHeight {
                    SpringAnimation { spring: 4.0; damping: 0.36; mass: 0.85; epsilon: 0.5 }
                }
                Behavior on opacity { NumberAnimation { duration: 150 } }
                Behavior on border.color { ColorAnimation { duration: 140 } }

                ColumnLayout {
                    id: proxyBarCol
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 10
                    spacing: 6

                    Text {
                        Layout.fillWidth: true
                        text: "Updater Proxy (port like 7890, http://127.0.0.1:7890, socks5://127.0.0.1:10808, or 'direct' to bypass system proxy):"
                        font.family: root.ff; font.pixelSize: 11; color: "#94A3B8"
                        wrapMode: Text.WordWrap
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        Rectangle {
                            Layout.fillWidth: true
                            Layout.preferredHeight: 32
                            radius: 7
                            color: "#090D16"
                            border.color: updProxyInput.activeFocus ? "#38BDF8" : "#26334D"
                            border.width: updProxyInput.activeFocus ? 1.5 : 1
                            clip: true

                            TextBarContextArea {
                                target: updProxyInput
                                focusOnLeftClick: true
                            }

                            TextInput {
                                id: updProxyInput
                                objectName: "updateModalProxyInput"
                                anchors.fill: parent
                                anchors.leftMargin: 10
                                anchors.rightMargin: 10
                                verticalAlignment: TextInput.AlignVCenter
                                font.family: "Cascadia Code, Consolas, monospace"
                                font.pixelSize: 11
                                color: "#F1F5F9"
                                selectionColor: "#0284C7"
                                selectedTextColor: "#FFFFFF"
                                selectByMouse: true
                                clip: true
                                text: root.activeProxy
                                Keys.onReturnPressed: if (root.updater) root.updater.setUpdaterProxy(text, true)
                                Keys.onEnterPressed: if (root.updater) root.updater.setUpdaterProxy(text, true)

                                TextBarContextArea {}

                                Text {
                                    anchors.fill: parent
                                    verticalAlignment: Text.AlignVCenter
                                    text: "e.g. 7890 or http://127.0.0.1:7890"
                                    font: parent.font
                                    color: "#475569"
                                    elide: Text.ElideRight
                                    visible: !updProxyInput.text && !updProxyInput.activeFocus
                                }
                            }
                        }

                        Btn {
                            label: "Apply & Check"
                            primary: true
                            onClicked: if (root.updater) root.updater.setUpdaterProxy(updProxyInput.text, true)
                        }

                        Btn {
                            visible: root.activeProxy !== "direct"
                            label: "Direct"
                            onClicked: {
                                updProxyInput.text = "direct"
                                if (root.updater) root.updater.setUpdaterProxy("direct", true)
                            }
                        }

                        Btn {
                            visible: updProxyInput.text.length > 0 || root.activeProxy.length > 0
                            label: "Clear"
                            onClicked: {
                                updProxyInput.text = ""
                                if (root.updater) root.updater.setUpdaterProxy("", false)
                            }
                        }
                    }
                }
            }

            // Versions
            RowLayout {
                spacing: 10
                visible: root.hasUpdate
                Chip { label: "v" + (root.updater ? root.updater.currentVersion : ""); tint: "#94A3B8" }
                Text { visible: root.hasUpdate; text: "→"; font.pixelSize: 16; color: "#64748B" }
                Chip {
                    visible: root.hasUpdate
                    label: "v" + (root.updater ? root.updater.latestVersion : "")
                    tint: "#38BDF8"
                    property real pop: root.isOpen && root.hasUpdate ? 1 : 0
                    Behavior on pop { SpringAnimation { spring: 4.2; damping: 0.34; mass: 1.0; epsilon: 0.002 } }
                    scale: 0.7 + 0.3 * pop
                    opacity: pop
                }
                Text {
                    visible: root.hasUpdate && root.updater.releaseDate.length > 0
                    text: root.updater ? root.updater.releaseDate : ""
                    font.family: root.ff; font.pixelSize: 12; color: "#64748B"
                }
            }

            // What's new
            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(180, notes.implicitHeight + 46)
                visible: root.hasUpdate && notes.text.length > 0
                radius: 12
                color: "#0D1119"
                border.color: "#1F2836"
                Text {
                    x: 14; y: 11
                    text: "WHAT'S NEW"
                    font.family: root.ff; font.pixelSize: 11; font.weight: Font.Bold; font.letterSpacing: 1
                    color: "#64748B"
                }
                Flickable {
                    anchors.fill: parent
                    anchors.topMargin: 32
                    anchors.margins: 14
                    contentHeight: notes.implicitHeight
                    clip: true
                    boundsBehavior: Flickable.StopAtBounds
                    Text {
                        id: notes
                        width: parent.width
                        text: root.updater ? String(root.updater.releaseNotes || "").replace(/^>\s*\[!CAUTION\]\s*\r?\n?/gm, "") : ""
                        textFormat: Text.MarkdownText
                        wrapMode: Text.WordWrap
                        font.family: root.ff; font.pixelSize: 12; color: "#CBD5E1"
                        onLinkActivated: (link) => Qt.openUrlExternally(link)
                    }
                }
            }

            // Running downloads: they stop, and Pawchive offers to resume them when it reopens
            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: warnText.implicitHeight + 22
                visible: root.hasUpdate && root.canSelfUpdate && root.downloadsRunning
                radius: 10
                color: root.confirmStop ? "#2A1F0A" : "#1A1710"
                border.color: root.confirmStop ? "#F59E0B" : "#5B4512"
                Behavior on color { ColorAnimation { duration: 160 } }
                Text {
                    id: warnText
                    anchors.fill: parent
                    anchors.margins: 11
                    wrapMode: Text.WordWrap
                    text: "Downloads are running. Updating stops them; Pawchive will offer to resume them when it opens again."
                    font.family: root.ff; font.pixelSize: 12; color: "#FDE68A"
                }
            }

            Text {
                Layout.fillWidth: true
                visible: root.hasUpdate
                wrapMode: Text.WordWrap
                text: root.canSelfUpdate
                    ? "Pawchive closes, the updater installs the new version (your settings, downloads and logs are never touched), and Pawchive opens again."
                    : (root.updater && root.updater.updateHint.length > 0
                        ? root.updater.updateHint
                        : "This install is managed externally. Open the Release page to install the latest package.")
                font.family: root.ff; font.pixelSize: 12; color: "#64748B"
            }

            // Buttons
            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                Btn { label: root.hasUpdate ? "Later" : "Close"; onClicked: root.isOpen = false }
                Text {
                    visible: !!root.updater && root.updater.releaseUrl.length > 0 && (root.canSelfUpdate || !root.hasUpdate)
                    text: "Release page"
                    font.family: root.ff; font.pixelSize: 12; font.underline: rpm.containsMouse
                    color: "#64748B"
                    MouseArea { id: rpm; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: root.updater.openReleasePage() }
                }
                Item { Layout.fillWidth: true }
                Btn {
                    visible: !root.hasUpdate && !root.checking
                    label: "Check again"
                    onClicked: root.updater.checkForUpdates(false)
                }
                Btn {
                    visible: root.hasUpdate && !root.canSelfUpdate
                    primary: true
                    label: "Open release page"
                    onClicked: root.updater.openReleasePage()
                }
                Btn {
                    visible: root.hasUpdate && root.canSelfUpdate
                    primary: true
                    warn: root.confirmStop
                    label: root.updater && root.updater.isLaunching ? "Starting the updater…"
                         : (root.confirmStop ? "Stop downloads and update" : "Update now")
                    onClicked: {
                        if (root.downloadsRunning && !root.confirmStop) { root.confirmStop = true; return }
                        root.updater.startUpdate()
                    }
                }
            }
        }
    }
}
