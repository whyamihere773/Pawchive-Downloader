import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "."

// Modular Creator Profile, Social Links, Actors, Secondary Fallback Sources & Legacy Adopt section
// embedded inside WatchlistSettingsModal (Issue #58).
Rectangle {
    id: secRoot
    required property var modal
    Layout.fillWidth: true
    implicitHeight: secCol.implicitHeight + 24
    radius: 10
    color: "#111622"
    border.color: "#1E2638"
    border.width: 1

    property string inlineError: ""

    function _toImageSource(rawPath) {
        var s = String(rawPath || "").trim()
        if (!s) return ""
        if (s.indexOf("http://") === 0 || s.indexOf("https://") === 0 || s.indexOf("file://") === 0) return s
        return "file:///" + s.replace(/\\/g, "/")
    }

    function addSecondarySource() {
        secRoot.inlineError = ""
        var raw = secSourceField.text.trim()
        if (!raw || !modal.bridge) return
        var res = modal.bridge.validateWatchlistSecondarySource(raw)
        if (!res || !res.ok) {
            secRoot.inlineError = (res && res.error) ? res.error : "Invalid fallback source URL."
            return
        }
        var cur = (modal.secondarySources || []).slice()
        for (var i = 0; i < cur.length; i++) {
            if (String(cur[i].url || "").toLowerCase() === String(res.url || "").toLowerCase()) {
                secSourceField.text = ""
                return
            }
        }
        cur.push({
            url: res.url,
            domain: res.domain,
            service: res.service,
            user_id: res.user_id,
            username: res.username || "",
            label: res.label || res.domain
        })
        modal.secondarySources = cur
        secSourceField.text = ""
    }

    function removeSecondarySource(idx) {
        var cur = (modal.secondarySources || []).slice()
        if (idx >= 0 && idx < cur.length) {
            cur.splice(idx, 1)
            modal.secondarySources = cur
        }
    }

    function addSocialLink() {
        secRoot.inlineError = ""
        var raw = socialLinkField.text.trim()
        if (!raw || !modal.bridge) return
        var res = modal.bridge.validateSocialLink(raw)
        if (!res || !res.ok) {
            secRoot.inlineError = (res && res.error) ? res.error : "Invalid social URL."
            return
        }
        var cur = (modal.socialLinks || []).slice()
        for (var i = 0; i < cur.length; i++) {
            if (String(cur[i].url || "").toLowerCase() === String(res.url || "").toLowerCase()) {
                socialLinkField.text = ""
                return
            }
        }
        cur.push({
            platform: res.platform,
            label: res.label,
            icon: res.icon,
            url: res.url
        })
        modal.socialLinks = cur
        socialLinkField.text = ""
    }

    function removeSocialLink(idx) {
        var cur = (modal.socialLinks || []).slice()
        if (idx >= 0 && idx < cur.length) {
            cur.splice(idx, 1)
            modal.socialLinks = cur
        }
    }

    function addActorTags() {
        var raw = actorInputField.text.trim()
        if (!raw) return
        var parts = raw.split(",")
        var cur = (modal.actorsList || []).slice()
        for (var i = 0; i < parts.length; i++) {
            var name = parts[i].trim()
            if (!name) continue
            var exists = false
            for (var j = 0; j < cur.length; j++) {
                if (String(cur[j]).toLowerCase() === name.toLowerCase()) { exists = true; break }
            }
            if (!exists) cur.push(name)
        }
        modal.actorsList = cur
        actorInputField.text = ""
    }

    function removeActorTag(idx) {
        var cur = (modal.actorsList || []).slice()
        if (idx >= 0 && idx < cur.length) {
            cur.splice(idx, 1)
            modal.actorsList = cur
        }
    }

    ColumnLayout {
        id: secCol
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: 12
        spacing: 10

        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            Text { text: "🎭"; font.pixelSize: 13 }
            Text {
                text: "Creator Profile, Fallback Sources & Actors"
                font.family: "Segoe UI, sans-serif"
                font.pixelSize: 12
                font.weight: Font.Bold
                color: "#E2E8F0"
                Layout.fillWidth: true
            }
            StyledButton {
                objectName: "adoptLegacyFromSettingsBtn"
                text: "Adopt Existing Files..."
                iconText: "📥"
                variant: "outline"
                implicitHeight: 28
                onClicked: modal.adoptLegacyRequested(modal.targetUserId, modal.targetService, modal.creatorName)
            }
        }

        // Portrait + Stable @Handle row
        RowLayout {
            Layout.fillWidth: true
            spacing: 12

            Rectangle {
                width: 50
                height: 50
                radius: 25
                color: "#172033"
                border.color: modal.avatarPath ? "#38BDF8" : "#2D3B54"
                border.width: 1.5
                clip: true

                Image {
                    anchors.fill: parent
                    source: secRoot._toImageSource(modal.avatarPath)
                    fillMode: Image.PreserveAspectCrop
                    visible: status === Image.Ready
                    asynchronous: true
                }

                Text {
                    anchors.centerIn: parent
                    visible: !modal.avatarPath
                    text: (modal.creatorName || "?").substring(0, 1).toUpperCase()
                    font.family: "Segoe UI, sans-serif"
                    font.pixelSize: 18
                    font.weight: Font.Bold
                    color: "#7DD3FC"
                }
            }

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 4

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    Text {
                        text: "Stable @Handle:"
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 11
                        color: "#94A3B8"
                    }
                    StyledTextField {
                        id: handleField
                        objectName: "profileUsernameField"
                        Layout.fillWidth: true
                        text: modal.username
                        placeholderText: "e.g. creator_handle (survives display name changes)"
                        onTextEdited: modal.username = text
                    }
                }

                RowLayout {
                    spacing: 6
                    StyledButton {
                        text: "Choose Photo"
                        iconText: "🖼️"
                        variant: "outline"
                        implicitHeight: 26
                        onClicked: {
                            if (!modal.bridge) return
                            var img = modal.bridge.browseProfileImageFile()
                            if (img) modal.avatarPath = img
                        }
                    }
                    StyledButton {
                        visible: modal.avatarPath.length > 0
                        text: "Clear Photo"
                        variant: "outline"
                        implicitHeight: 26
                        onClicked: modal.avatarPath = ""
                    }
                }
            }
        }

        Rectangle { Layout.fillWidth: true; height: 1; color: "#1B2334" }

        // Secondary / Fallback Sources (e.g. cum.st master + coomerfans fallback)
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 6

            Text {
                text: "Secondary / Fallback Sources (fill missing periods & files while keeping master authoritative)"
                font.family: "Segoe UI, sans-serif"
                font.pixelSize: 11
                font.weight: 600
                color: "#CBD5E1"
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 6
                StyledTextField {
                    id: secSourceField
                    objectName: "secondarySourceUrlField"
                    Layout.fillWidth: true
                    placeholderText: "Paste backup creator URL (e.g. https://coomerfans.com/u/onlyfans/123/handle)"
                    onAccepted: secRoot.addSecondarySource()
                }
                StyledButton {
                    objectName: "addSecondarySourceBtn"
                    text: "Add Source"
                    iconText: "+"
                    variant: "outline"
                    implicitHeight: 34
                    onClicked: secRoot.addSecondarySource()
                }
            }

            Flow {
                Layout.fillWidth: true
                spacing: 6
                visible: (modal.secondarySources || []).length > 0

                Repeater {
                    model: modal.secondarySources || []
                    Rectangle {
                        height: 24
                        implicitWidth: srcPillRow.implicitWidth + 14
                        radius: 12
                        color: "#102337"
                        border.color: "#0284C7"
                        border.width: 1

                        Row {
                            id: srcPillRow
                            anchors.centerIn: parent
                            spacing: 6
                            Text {
                                text: "🔗 " + (modelData.label || modelData.domain || "Source")
                                font.family: "Segoe UI, sans-serif"
                                font.pixelSize: 10
                                font.weight: 600
                                color: "#7DD3FC"
                                anchors.verticalCenter: parent.verticalCenter
                            }
                            Text {
                                text: "✕"
                                font.pixelSize: 10
                                color: "#94A3B8"
                                anchors.verticalCenter: parent.verticalCenter
                                MouseArea {
                                    anchors.fill: parent
                                    anchors.margins: -4
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: secRoot.removeSecondarySource(index)
                                }
                            }
                        }
                    }
                }
            }
        }

        Rectangle { Layout.fillWidth: true; height: 1; color: "#1B2334" }

        // Social Links (X/Twitter, Instagram, TikTok, etc.)
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 6

            Text {
                text: "Social Links (X / Twitter, Instagram, TikTok, Linktree, etc.)"
                font.family: "Segoe UI, sans-serif"
                font.pixelSize: 11
                font.weight: 600
                color: "#CBD5E1"
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 6
                StyledTextField {
                    id: socialLinkField
                    objectName: "socialLinkUrlField"
                    Layout.fillWidth: true
                    placeholderText: "e.g. https://x.com/handle or https://instagram.com/handle"
                    onAccepted: secRoot.addSocialLink()
                }
                StyledButton {
                    objectName: "addSocialLinkBtn"
                    text: "Add Link"
                    iconText: "+"
                    variant: "outline"
                    implicitHeight: 34
                    onClicked: secRoot.addSocialLink()
                }
            }

            Flow {
                Layout.fillWidth: true
                spacing: 6
                visible: (modal.socialLinks || []).length > 0

                Repeater {
                    model: modal.socialLinks || []
                    Rectangle {
                        height: 24
                        implicitWidth: socPillRow.implicitWidth + 14
                        radius: 12
                        color: "#1B1630"
                        border.color: "#7C3AED"
                        border.width: 1

                        Row {
                            id: socPillRow
                            anchors.centerIn: parent
                            spacing: 6
                            Text {
                                text: (modelData.icon || "🌐") + " " + (modelData.label || "Link")
                                font.family: "Segoe UI, sans-serif"
                                font.pixelSize: 10
                                font.weight: 600
                                color: "#DDD6FE"
                                anchors.verticalCenter: parent.verticalCenter
                                MouseArea {
                                    anchors.fill: parent
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: if (modelData.url) Qt.openUrlExternally(modelData.url)
                                }
                            }
                            Text {
                                text: "✕"
                                font.pixelSize: 10
                                color: "#94A3B8"
                                anchors.verticalCenter: parent.verticalCenter
                                MouseArea {
                                    anchors.fill: parent
                                    anchors.margins: -4
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: secRoot.removeSocialLink(index)
                                }
                            }
                        }
                    }
                }
            }
        }

        Rectangle { Layout.fillWidth: true; height: 1; color: "#1B2334" }

        // Actors / Performers tags
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 6

            Text {
                text: "Actors / Performers (group & filter videos across multiple creators)"
                font.family: "Segoe UI, sans-serif"
                font.pixelSize: 11
                font.weight: 600
                color: "#CBD5E1"
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 6
                StyledTextField {
                    id: actorInputField
                    objectName: "actorTagInputField"
                    Layout.fillWidth: true
                    placeholderText: "Add actor name(s), comma-separated..."
                    onAccepted: secRoot.addActorTags()
                }
                StyledButton {
                    objectName: "addActorTagBtn"
                    text: "Add Actor"
                    iconText: "+"
                    variant: "outline"
                    implicitHeight: 34
                    onClicked: secRoot.addActorTags()
                }
            }

            Flow {
                Layout.fillWidth: true
                spacing: 6
                visible: (modal.actorsList || []).length > 0

                Repeater {
                    model: modal.actorsList || []
                    Rectangle {
                        height: 24
                        implicitWidth: actPillRow.implicitWidth + 14
                        radius: 12
                        color: "#271429"
                        border.color: "#DB2777"
                        border.width: 1

                        Row {
                            id: actPillRow
                            anchors.centerIn: parent
                            spacing: 6
                            Text {
                                text: "🎭 " + modelData
                                font.family: "Segoe UI, sans-serif"
                                font.pixelSize: 10
                                font.weight: 600
                                color: "#FBCFE8"
                                anchors.verticalCenter: parent.verticalCenter
                            }
                            Text {
                                text: "✕"
                                font.pixelSize: 10
                                color: "#94A3B8"
                                anchors.verticalCenter: parent.verticalCenter
                                MouseArea {
                                    anchors.fill: parent
                                    anchors.margins: -4
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: secRoot.removeActorTag(index)
                                }
                            }
                        }
                    }
                }
            }
        }

        Text {
            visible: secRoot.inlineError.length > 0
            text: secRoot.inlineError
            font.family: "Segoe UI, sans-serif"
            font.pixelSize: 11
            color: "#F87171"
            wrapMode: Text.WordWrap
            Layout.fillWidth: true
        }
    }
}
