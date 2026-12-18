import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "."

// ═══════════════════════════════════════════════════════════════════════════
// ── 🔐 Cloud link password window ────────────────────────────────────────
// Opens when a Gofile / Proton Drive / … link is password-protected (from
// Select Posts or a download). Several locked links are asked one after the
// other. Confirming tries the link again with the typed password.
// ═══════════════════════════════════════════════════════════════════════════
Item {
    id: pwModal
    property var bridge: null
    property var queue: []                 // [{url, host, message, wrong}]
    property var current: null
    property bool rememberForLink: true        // reuse it for this link next time
    property bool addToBank: false             // also try it on archives (Password Bank)
    property bool showPlain: false
    readonly property bool isOpen: current !== null

    function tr(key, fallback) {
        if (typeof Lang === "undefined" || !Lang) return fallback !== undefined ? fallback : key
        var _ = Lang.activeLanguage
        var res = Lang.t(key)
        return (res && res !== key) ? res : (fallback !== undefined ? fallback : res)
    }

    function enqueue(req) {
        for (var i = 0; i < queue.length; i++)
            if (queue[i].url === req.url) return            // already waiting for this link
        if (current && current.url === req.url) {
            current = req                                     // asked again: the password was wrong
            pwShake.restart()
            resetInput()
            return
        }
        var q = queue.slice(); q.push(req); queue = q
        if (!current) next()
    }
    function next() {
        if (queue.length === 0) { current = null; return }
        var q = queue.slice(); current = q.shift(); queue = q
        resetInput()
        if (current.wrong) pwShake.restart()
    }
    function resetInput() {
        pwInput.text = ""
        showPlain = false
        Qt.callLater(function() { if (pwModal.isOpen) pwInput.forceActiveFocus() })
    }
    function submit() {
        submitWith(pwInput.text)
    }
    function submitWith(pw) {
        if (!current || !pw || pw.length === 0) return
        if (bridge) bridge.submitCloudPassword(current.url, pw, rememberForLink, addToBank)
        next()
    }
    function skip() {
        if (current && bridge) bridge.cancelCloudPassword(current.url)
        next()
    }

    Connections {
        target: pwModal.bridge
        ignoreUnknownSignals: true
        function onCloudPasswordRequested(url, host, message, wrong) {
            pwModal.enqueue({ "url": url, "host": host, "message": message, "wrong": wrong })
        }
    }

    anchors.fill: parent
    z: 1000
    visible: opacity > 0.01
    opacity: isOpen ? 1.0 : 0.0
    Behavior on opacity { NumberAnimation { duration: 180; easing.type: Easing.OutQuad } }

    // Backdrop: swallows clicks behind the window
    Rectangle {
        anchors.fill: parent
        color: "#000000"
        opacity: 0.72
        MouseArea { anchors.fill: parent; hoverEnabled: true; onClicked: {} }
    }

    Rectangle {
        id: card
        anchors.centerIn: parent
        width: Math.min(480, parent.width - 40)
        height: col.implicitHeight + 40
        radius: 14
        color: "#0F141C"
        border.color: "#F59E0B"
        border.width: 1
        scale: pwModal.isOpen ? 1.0 : 0.86
        transformOrigin: Item.Center
        Behavior on scale { SpringAnimation { spring: 6.5; damping: 0.58; mass: 1.1; epsilon: 0.001 } }

        Keys.onEscapePressed: pwModal.skip()

        ColumnLayout {
            id: col
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 20 }
            spacing: 12

            RowLayout {
                spacing: 10
                Layout.fillWidth: true
                Text { text: "🔐"; font.pixelSize: 20 }
                ColumnLayout {
                    spacing: 2
                    Layout.fillWidth: true
                    Text {
                        text: (pwModal.current ? pwModal.current.host + " — " : "") + pwModal.tr("cloud_pw_title", "Password Required")
                        font.family: "Segoe UI, Inter, sans-serif"
                        font.pixelSize: 14
                        font.weight: 700
                        color: "#FCD34D"
                        Layout.fillWidth: true
                        elide: Text.ElideRight
                    }
                    Text {
                        text: pwModal.current ? pwModal.current.message : ""
                        font.pixelSize: 10
                        color: "#94A3B8"
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }
                }
                Text {
                    text: "✕"
                    font.pixelSize: 14
                    color: closeMouse.containsMouse ? "#F1F5F9" : "#64748B"
                    MouseArea {
                        id: closeMouse
                        anchors.fill: parent
                        anchors.margins: -6
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: pwModal.skip()
                    }
                }
            }

            // The link
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: linkTxt.implicitHeight + 16
                radius: 8
                color: "#131924"
                border.color: "#1E2D42"
                border.width: 1
                Text {
                    id: linkTxt
                    anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 10 }
                    text: "🔗  " + (pwModal.current ? pwModal.current.url : "")
                    font.pixelSize: 11
                    color: "#38BDF8"
                    elide: Text.ElideMiddle
                }
            }

            // Wrong password banner (grows in with a spring)
            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: (pwModal.current && pwModal.current.wrong) ? wrongTxt.implicitHeight + 14 : 0
                Behavior on Layout.preferredHeight { SpringAnimation { spring: 5; damping: 0.6 } }
                clip: true
                radius: 6
                color: "#3B0A0A"
                border.color: "#EF4444"
                border.width: 1
                opacity: (pwModal.current && pwModal.current.wrong) ? 1 : 0
                Behavior on opacity { NumberAnimation { duration: 140 } }
                Text {
                    id: wrongTxt
                    anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 8 }
                    text: "⚠️  " + pwModal.tr("cloud_pw_wrong", "That password didn't work. Try again.")
                    font.pixelSize: 10
                    color: "#FCA5A5"
                    wrapMode: Text.WordWrap
                }
            }

            Rectangle {
                id: inputBox
                Layout.fillWidth: true
                Layout.preferredHeight: 36
                radius: 7
                color: pwInput.activeFocus ? "#0B1420" : "#0B0E14"
                border.color: (pwModal.current && pwModal.current.wrong) ? "#F87171" : (pwInput.activeFocus ? "#38BDF8" : "#334155")
                border.width: pwInput.activeFocus ? 1.5 : 1

                SequentialAnimation {
                    id: pwShake
                    SpringAnimation { target: inputBox; property: "Layout.leftMargin"; to: 8; spring: 9; damping: 0.2 }
                    SpringAnimation { target: inputBox; property: "Layout.leftMargin"; to: 0; spring: 6; damping: 0.25 }
                }

                // Browser-bar behaviour: first click focuses and selects everything
                TextBarContextArea { target: pwInput; focusOnLeftClick: true }

                Item {
                    anchors { fill: parent; leftMargin: 10; rightMargin: 6 }
                    Text {
                        id: keyIcon
                        anchors { left: parent.left; verticalCenter: parent.verticalCenter }
                        text: "🔑"
                        font.pixelSize: 12
                    }
                    Text {
                        id: eye
                        anchors { right: parent.right; verticalCenter: parent.verticalCenter }
                        text: pwModal.showPlain ? "🔒" : "👁️"
                        font.pixelSize: 12
                        color: eyeMouse.containsMouse ? "#F1F5F9" : "#64748B"
                        MouseArea {
                            id: eyeMouse
                            anchors.fill: parent
                            anchors.margins: -4
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: pwModal.showPlain = !pwModal.showPlain
                        }
                    }
                    TextInput {
                        id: pwInput
                        anchors { left: keyIcon.right; leftMargin: 6; right: eye.left; rightMargin: 6; top: parent.top; bottom: parent.bottom }
                        verticalAlignment: TextInput.AlignVCenter
                        font.pixelSize: 12
                        font.family: "Segoe UI, Inter, sans-serif"
                        color: "#E2E8F0"
                        selectionColor: "#0284C7"
                        selectedTextColor: "#FFFFFF"
                        selectByMouse: true
                        clip: true
                        echoMode: pwModal.showPlain ? TextInput.Normal : TextInput.Password
                        onAccepted: pwModal.submit()
                        Keys.onEscapePressed: pwModal.skip()
                        TextBarContextArea {}
                        Text {
                            anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter }
                            elide: Text.ElideRight
                            text: pwModal.tr("cloud_pw_placeholder", "Enter the link's password…")
                            font.pixelSize: 12
                            color: "#475569"
                            visible: pwInput.text.length === 0 && !pwInput.activeFocus
                        }
                    }
                }
            }

            StyledCheckBox {
                text: pwModal.tr("cloud_pw_remember_link", "Remember for this link (used automatically next time)")
                checked: pwModal.rememberForLink
                onToggled: pwModal.rememberForLink = checked
            }
            StyledCheckBox {
                text: pwModal.tr("cloud_pw_add_bank", "Also try it on archives (add to the Password Bank)")
                checked: pwModal.addToBank
                onToggled: pwModal.addToBank = checked
            }

            // Passwords that opened links before, on any host (creators often reuse one).
            // They were already tried automatically; click one to try it again.
            Text {
                visible: usedList.count > 0
                text: pwModal.tr("cloud_pw_used_title", "Passwords that worked before") + "  (" + usedList.count + ")"
                font.pixelSize: 11
                font.weight: Font.Medium
                color: "#94A3B8"
            }
            Rectangle {
                visible: usedList.count > 0
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(usedList.count, 5) * 30 + 8
                radius: 8
                color: "#0B0E14"
                border.color: "#1E2D42"
                border.width: 1
                clip: true
                ListView {
                    id: usedList
                    anchors { fill: parent; margins: 4 }
                    model: pwModal.bridge ? pwModal.bridge.cloudUsedPasswords : []
                    boundsBehavior: Flickable.StopAtBounds
                    reuseItems: true
                    delegate: Rectangle {
                        id: usedRow
                        required property var modelData
                        width: ListView.view.width
                        height: 30
                        radius: 6
                        color: rowMouse.containsMouse ? "#16202E" : "transparent"
                        Behavior on color { ColorAnimation { duration: 120 } }
                        scale: rowMouse.pressed ? 0.98 : 1.0
                        Behavior on scale { SpringAnimation { spring: 4; damping: 0.4 } }
                        MouseArea {
                            id: rowMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: pwModal.submitWith(usedRow.modelData.password)
                        }
                        RowLayout {
                            anchors { fill: parent; leftMargin: 8; rightMargin: 6 }
                            spacing: 8
                            Text {
                                text: pwModal.showPlain ? usedRow.modelData.password
                                                        : "•".repeat(Math.min(12, usedRow.modelData.password.length))
                                font.family: "Consolas, monospace"
                                font.pixelSize: 11
                                color: "#E2E8F0"
                                elide: Text.ElideRight
                                Layout.fillWidth: true
                            }
                            Text {
                                text: usedRow.modelData.hosts + " · " + usedRow.modelData.when
                                font.pixelSize: 9
                                color: "#64748B"
                                elide: Text.ElideRight
                                Layout.maximumWidth: 170
                            }
                            Text {
                                text: "✕"
                                font.pixelSize: 11
                                color: forgetMouse.containsMouse ? "#F87171" : "#475569"
                                MouseArea {
                                    id: forgetMouse
                                    anchors.fill: parent
                                    anchors.margins: -5
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: if (pwModal.bridge) pwModal.bridge.forgetCloudPassword(usedRow.modelData.password)
                                }
                            }
                        }
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Text {
                    visible: pwModal.queue.length > 0
                    text: pwModal.queue.length + " " + pwModal.tr("cloud_pw_more", "more locked link(s) waiting")
                    font.pixelSize: 10
                    color: "#64748B"
                }
                Item { Layout.fillWidth: true }
                StyledButton {
                    text: pwModal.tr("dialog_skip", "Skip")
                    variant: "ghost"
                    onClicked: pwModal.skip()
                }
                StyledButton {
                    text: pwModal.tr("cloud_pw_unlock", "Unlock")
                    iconText: "🔓"
                    variant: "primary"
                    enabled: pwInput.text.length > 0
                    onClicked: pwModal.submit()
                }
            }
        }
    }
}
