import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "."

// Tab 3 of WatchlistLayoutModal: Online Download & Content Filter options.
// Clearly informs the user that changing online options requires fetching from the server
// (either downloading only missing/new files not on disk, or wiping & re-downloading the whole artist).
ColumnLayout {
    id: tabRoot
    required property var modal
    required property bool isNarrow
    spacing: 10

    function syncTextFields() {
        exactExtField.text = tabRoot.modal.optExactExtensions
        charsField.text = tabRoot.modal.optCharacters
        skipWordsField.text = tabRoot.modal.optSkipWords
        dateAfterField.text = tabRoot.modal.optDateAfter
        dateBeforeField.text = tabRoot.modal.optDateBefore
        minSizeField.text = tabRoot.modal.optMinFileSize
        maxSizeField.text = tabRoot.modal.optMaxFileSize
    }

    // Online Download Action Selector & Notice Banner
    Rectangle {
        Layout.fillWidth: true
        implicitHeight: noticeCol.implicitHeight + 20
        radius: 8
        color: tabRoot.modal.optOnlineAction === "full_redownload"
            ? "#261215"
            : (tabRoot.modal.optOnlineAction === "missing_only" ? "#0D1E2E" : "#121726")
        border.color: tabRoot.modal.optOnlineAction === "full_redownload"
            ? "#EF4444"
            : (tabRoot.modal.optOnlineAction === "missing_only" ? "#0284C7" : "#334155")
        border.width: 1
        Behavior on color { ColorAnimation { duration: 150 } }
        Behavior on border.color { ColorAnimation { duration: 150 } }

        ColumnLayout {
            id: noticeCol
            anchors.fill: parent
            anchors.margins: 10
            spacing: 8

            Text {
                Layout.fillWidth: true
                text: tabRoot.modal.optOnlineAction === "full_redownload"
                    ? "⚠️ ONLINE ACTION: WIPE & RE-DOWNLOAD WHOLE ARTIST"
                    : (tabRoot.modal.optOnlineAction === "missing_only"
                        ? "🌐 ONLINE ACTION: DOWNLOAD MISSING / NEW FILES NOT ON DISK"
                        : "🌐 ONLINE OPTIONS REQUIRE FETCHING FROM SERVER")
                font.family: "Segoe UI, sans-serif"
                font.pixelSize: 11
                font.weight: 700
                color: tabRoot.modal.optOnlineAction === "full_redownload"
                    ? "#FCA5A5"
                    : (tabRoot.modal.optOnlineAction === "missing_only" ? "#7DD3FC" : "#FBBF24")
                wrapMode: Text.WordWrap
            }

            Text {
                Layout.fillWidth: true
                text: {
                    if (tabRoot.modal.optOnlineAction === "full_redownload") {
                        return "Existing local files for the selected creator(s) will be deleted and re-downloaded from scratch using all settings chosen in this modal."
                    }
                    if (tabRoot.modal.optOnlineAction === "missing_only") {
                        return "Your local layout settings run offline first, then the app scans online and downloads only new/missing files not already on disk."
                    }
                    return "Changing any filter or content option below cannot be done offline — pick whether to download only missing/new files not on disk, or re-download the whole artist."
                }
                font.family: "Segoe UI, sans-serif"
                font.pixelSize: 10
                color: "#CBD5E1"
                wrapMode: Text.WordWrap
            }

            StyledComboBox {
                objectName: "layoutOnlineActionCombo"
                Layout.fillWidth: true
                value: tabRoot.modal.optOnlineAction
                model: [
                    { text: "Offline Only (Do Not Download — Local Layout Only)", value: "none" },
                    { text: "Download Missing / New Files Only (Keep Existing Disk Files)", value: "missing_only" },
                    { text: "Re-download Whole Artist (Wipe Existing Files & Download Fresh)", value: "full_redownload" }
                ]
                onValuePicked: function(val) { tabRoot.modal.optOnlineAction = String(val) }
            }
        }
    }

    // Section 1: File & Keyword Filters
    Rectangle {
        Layout.fillWidth: true
        implicitHeight: filterCol.implicitHeight + 20
        radius: 8
        color: "#121726"
        border.color: "#1E2638"
        border.width: 1

        ColumnLayout {
            id: filterCol
            anchors.fill: parent
            anchors.margins: 10
            spacing: 9

            Text {
                text: "ONLINE FILTERS (APPLIED DURING DOWNLOAD)"
                font.family: "Segoe UI, sans-serif"
                font.pixelSize: 11
                font.weight: 700
                color: "#A78BFA"
            }

            GridLayout {
                Layout.fillWidth: true
                columns: tabRoot.isNarrow ? 1 : 2
                columnSpacing: 10
                rowSpacing: 8

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    Text { text: "File Types"; font.pixelSize: 11; color: "#CBD5E1" }
                    StyledComboBox {
                        objectName: "layoutOnlineFileTypeCombo"
                        Layout.fillWidth: true
                        value: tabRoot.modal.optFileType
                        model: [
                            { text: "All Files", value: "all" },
                            { text: "Images Only", value: "images" },
                            { text: "Videos Only", value: "videos" },
                            { text: "Audio Only", value: "audio" },
                            { text: "Archives Only", value: "archives" }
                        ]
                        onValuePicked: function(val) {
                            tabRoot.modal.optFileType = String(val)
                            tabRoot.modal.markOnlineOptionEdited()
                        }
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    Text { text: "Exact Extensions (e.g. .png,.mp4)"; font.pixelSize: 11; color: "#CBD5E1"; elide: Text.ElideRight; Layout.fillWidth: true }
                    StyledTextField {
                        id: exactExtField
                        Layout.fillWidth: true
                        placeholderText: "Optional CSV extensions"
                        onTextEdited: {
                            tabRoot.modal.optExactExtensions = text
                            tabRoot.modal.markOnlineOptionEdited()
                        }
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    Text { text: "Include Keywords / Characters"; font.pixelSize: 11; color: "#CBD5E1"; elide: Text.ElideRight; Layout.fillWidth: true }
                    StyledTextField {
                        id: charsField
                        Layout.fillWidth: true
                        placeholderText: "Optional CSV terms"
                        onTextEdited: {
                            tabRoot.modal.optCharacters = text
                            tabRoot.modal.markOnlineOptionEdited()
                        }
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    Text { text: "Keyword Match Scope"; font.pixelSize: 11; color: "#CBD5E1" }
                    StyledComboBox {
                        Layout.fillWidth: true
                        value: tabRoot.modal.optCharacterScope
                        model: [
                            { text: "Post Title", value: "title" },
                            { text: "Title + Body", value: "content" },
                            { text: "Tags", value: "tags" },
                            { text: "All (Title, Body, Tags, Comments)", value: "all" }
                        ]
                        onValuePicked: function(val) {
                            tabRoot.modal.optCharacterScope = String(val)
                            tabRoot.modal.markOnlineOptionEdited()
                        }
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    Text { text: "Skip Words"; font.pixelSize: 11; color: "#CBD5E1" }
                    StyledTextField {
                        id: skipWordsField
                        Layout.fillWidth: true
                        placeholderText: "Optional CSV terms to skip"
                        onTextEdited: {
                            tabRoot.modal.optSkipWords = text
                            tabRoot.modal.markOnlineOptionEdited()
                        }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4
                        Text { text: "Date After"; font.pixelSize: 11; color: "#CBD5E1" }
                        StyledTextField {
                            id: dateAfterField
                            Layout.fillWidth: true
                            placeholderText: "YYYY-MM-DD"
                            onTextEdited: {
                                tabRoot.modal.optDateAfter = text
                                tabRoot.modal.markOnlineOptionEdited()
                            }
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4
                        Text { text: "Date Before"; font.pixelSize: 11; color: "#CBD5E1" }
                        StyledTextField {
                            id: dateBeforeField
                            Layout.fillWidth: true
                            placeholderText: "YYYY-MM-DD"
                            onTextEdited: {
                                tabRoot.modal.optDateBefore = text
                                tabRoot.modal.markOnlineOptionEdited()
                            }
                        }
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    Text { text: "Min File Size (e.g. 1 MB)"; font.pixelSize: 11; color: "#CBD5E1"; elide: Text.ElideRight; Layout.fillWidth: true }
                    StyledTextField {
                        id: minSizeField
                        Layout.fillWidth: true
                        placeholderText: "Optional minimum size"
                        onTextEdited: {
                            tabRoot.modal.optMinFileSize = text
                            tabRoot.modal.markOnlineOptionEdited()
                        }
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    Text { text: "Max File Size (e.g. 500 MB)"; font.pixelSize: 11; color: "#CBD5E1"; elide: Text.ElideRight; Layout.fillWidth: true }
                    StyledTextField {
                        id: maxSizeField
                        Layout.fillWidth: true
                        placeholderText: "Optional maximum size"
                        onTextEdited: {
                            tabRoot.modal.optMaxFileSize = text
                            tabRoot.modal.markOnlineOptionEdited()
                        }
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.columnSpan: tabRoot.isNarrow ? 1 : 2
                    spacing: 4
                    Text { text: "Pawchive Expiring / Temporary Files"; font.pixelSize: 11; color: "#CBD5E1" }
                    StyledComboBox {
                        objectName: "layoutOnlinePawchiveTempCombo"
                        Layout.fillWidth: true
                        value: tabRoot.modal.optPawchiveTempFilesMode
                        model: [
                            { text: "All Files (Expiring + Permanent)", value: "all" },
                            { text: "Expiring First (Priority Queue)", value: "temp_first" },
                            { text: "Expiring Only (Filter)", value: "temp_only" },
                            { text: "Permanent Only (Skip Expiring)", value: "permanent_only" }
                        ]
                        onValuePicked: function(val) {
                            tabRoot.modal.optPawchiveTempFilesMode = String(val)
                            tabRoot.modal.markOnlineOptionEdited()
                        }
                    }
                }
            }
        }
    }

    // Section 2: Online Content Sources & Toggles
    Rectangle {
        Layout.fillWidth: true
        implicitHeight: togglesCol.implicitHeight + 20
        radius: 8
        color: "#121726"
        border.color: "#1E2638"
        border.width: 1

        ColumnLayout {
            id: togglesCol
            anchors.fill: parent
            anchors.margins: 10
            spacing: 8

            Text {
                text: "CONTENT SOURCES & DOWNLOAD OPTIONS"
                font.family: "Segoe UI, sans-serif"
                font.pixelSize: 11
                font.weight: 700
                color: "#38BDF8"
            }

            GridLayout {
                Layout.fillWidth: true
                columns: tabRoot.isNarrow ? 1 : 2
                columnSpacing: 10
                rowSpacing: 8

                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    StyledSwitch {
                        checked: tabRoot.modal.optSkipArchives; accentColor: "#A78BFA"
                        onToggled: function(v) { tabRoot.modal.optSkipArchives = v; tabRoot.modal.markOnlineOptionEdited() }
                    }
                    Text { Layout.fillWidth: true; text: "Skip Archives (.zip/.rar/.psd)"; font.pixelSize: 11; color: "#E2E8F0"; wrapMode: Text.WordWrap }
                }

                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    StyledSwitch {
                        checked: tabRoot.modal.optThumbnailsOnly; accentColor: "#A78BFA"
                        onToggled: function(v) { tabRoot.modal.optThumbnailsOnly = v; tabRoot.modal.markOnlineOptionEdited() }
                    }
                    Text { Layout.fillWidth: true; text: "Thumbnails Only (Images)"; font.pixelSize: 11; color: "#E2E8F0"; wrapMode: Text.WordWrap }
                }

                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    StyledSwitch {
                        checked: tabRoot.modal.optDownloadDms; accentColor: "#A78BFA"
                        onToggled: function(v) { tabRoot.modal.optDownloadDms = v; tabRoot.modal.markOnlineOptionEdited() }
                    }
                    Text { Layout.fillWidth: true; text: "Download Direct Messages (DMs)"; font.pixelSize: 11; color: "#E2E8F0"; wrapMode: Text.WordWrap }
                }

                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    StyledSwitch {
                        checked: tabRoot.modal.optDownloadEmbeds; accentColor: "#A78BFA"
                        onToggled: function(v) { tabRoot.modal.optDownloadEmbeds = v; tabRoot.modal.markOnlineOptionEdited() }
                    }
                    Text { Layout.fillWidth: true; text: "Download Embeds / Linked Media"; font.pixelSize: 11; color: "#E2E8F0"; wrapMode: Text.WordWrap }
                }

                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    StyledSwitch {
                        checked: tabRoot.modal.optScanContentImages; accentColor: "#A78BFA"
                        onToggled: function(v) { tabRoot.modal.optScanContentImages = v; tabRoot.modal.markOnlineOptionEdited() }
                    }
                    Text { Layout.fillWidth: true; text: "Scan Inline Content Images"; font.pixelSize: 11; color: "#E2E8F0"; wrapMode: Text.WordWrap }
                }

                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    StyledSwitch {
                        checked: tabRoot.modal.optDownloadRevisions; accentColor: "#A78BFA"
                        onToggled: function(v) { tabRoot.modal.optDownloadRevisions = v; tabRoot.modal.markOnlineOptionEdited() }
                    }
                    Text { Layout.fillWidth: true; text: "Download Post Revisions"; font.pixelSize: 11; color: "#E2E8F0"; wrapMode: Text.WordWrap }
                }

                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    StyledSwitch {
                        checked: tabRoot.modal.optSavePostMetadata; accentColor: "#A78BFA"
                        onToggled: function(v) { tabRoot.modal.optSavePostMetadata = v; tabRoot.modal.markOnlineOptionEdited() }
                    }
                    Text { Layout.fillWidth: true; text: "Save post_info.txt Metadata"; font.pixelSize: 11; color: "#E2E8F0"; wrapMode: Text.WordWrap }
                }

                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    StyledSwitch {
                        checked: tabRoot.modal.optSavePostLinks; accentColor: "#0EA5E9"
                        onToggled: function(v) { tabRoot.modal.optSavePostLinks = v; tabRoot.modal.markOnlineOptionEdited() }
                    }
                    Text { Layout.fillWidth: true; text: "Save post_links.txt (Extracted Links)"; font.pixelSize: 11; color: "#E2E8F0"; wrapMode: Text.WordWrap }
                }

                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    StyledSwitch {
                        checked: tabRoot.modal.optSkipPostCovers; accentColor: "#A78BFA"
                        onToggled: function(v) { tabRoot.modal.optSkipPostCovers = v; tabRoot.modal.markOnlineOptionEdited() }
                    }
                    Text { Layout.fillWidth: true; text: "Skip Post Covers"; font.pixelSize: 11; color: "#E2E8F0"; wrapMode: Text.WordWrap }
                }
            }
        }
    }
}
