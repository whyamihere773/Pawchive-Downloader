import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "."

// Tab 1 of WatchlistLayoutModal: Offline Folder Structure & File Naming options.
ColumnLayout {
    id: tabRoot
    required property var modal
    required property bool isNarrow
    spacing: 10

    function syncTextFields() {
        templateField.text = tabRoot.modal.optFilenameTemplate
        removeWordsField.text = tabRoot.modal.optRemoveWords
    }

    // Section 1: Folder Structure
    Rectangle {
        Layout.fillWidth: true
        implicitHeight: folderCol.implicitHeight + 20
        radius: 8
        color: "#121726"
        border.color: "#1E2638"
        border.width: 1

        ColumnLayout {
            id: folderCol
            anchors.fill: parent
            anchors.margins: 10
            spacing: 9

            Text {
                text: "FOLDER STRUCTURE (OFFLINE)"
                font.family: "Segoe UI, sans-serif"
                font.pixelSize: 11
                font.weight: 700
                color: "#34D399"
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                StyledSwitch {
                    objectName: "layoutSubfolderPerPostSwitch"
                    checked: tabRoot.modal.optSubfolderPerPost
                    accentColor: "#10B981"
                    onToggled: function(val) { tabRoot.modal.optSubfolderPerPost = val }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 1
                    Text {
                        Layout.fillWidth: true
                        text: "Subfolder Per Post"
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 12
                        font.weight: 600
                        color: "#E2E8F0"
                        wrapMode: Text.WordWrap
                    }
                    Text {
                        Layout.fillWidth: true
                        text: "Keep each post in its own folder, or turn off to flatten files into the creator root."
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 10
                        color: "#94A3B8"
                        wrapMode: Text.WordWrap
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                enabled: tabRoot.modal.optSubfolderPerPost
                opacity: enabled ? 1.0 : 0.45
                Behavior on opacity { NumberAnimation { duration: 150 } }
                StyledSwitch {
                    objectName: "layoutDatePrefixSwitch"
                    checked: tabRoot.modal.optDatePrefix
                    accentColor: "#10B981"
                    onToggled: function(val) { tabRoot.modal.optDatePrefix = val }
                }
                Text {
                    Layout.fillWidth: true
                    text: "Date Prefix on Post Folders ([2026-03-15] Title)"
                    font.family: "Segoe UI, sans-serif"
                    font.pixelSize: 12
                    color: "#E2E8F0"
                    wrapMode: Text.WordWrap
                }
            }

            GridLayout {
                Layout.fillWidth: true
                columns: tabRoot.isNarrow ? 1 : 2
                columnSpacing: 10
                rowSpacing: 8

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    Text {
                        Layout.fillWidth: true
                        text: "Sort by Date Folder"
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 11
                        color: "#CBD5E1"
                        elide: Text.ElideRight
                    }
                    StyledComboBox {
                        objectName: "layoutDateFolderCombo"
                        Layout.fillWidth: true
                        value: tabRoot.modal.optDateFolderMode
                        model: [
                            { text: "Off", value: "none" },
                            { text: "By Year (2026)", value: "year" },
                            { text: "By Month (2026-03)", value: "month" },
                            { text: "Year → Month (2026/03)", value: "year_month" }
                        ]
                        onValuePicked: function(val) { tabRoot.modal.optDateFolderMode = String(val) }
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    Text {
                        Layout.fillWidth: true
                        text: "Group by File Type"
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 11
                        color: "#CBD5E1"
                        elide: Text.ElideRight
                    }
                    StyledComboBox {
                        objectName: "layoutGroupFileTypeCombo"
                        Layout.fillWidth: true
                        value: tabRoot.modal.optGroupFileType
                        model: [
                            { text: "No Grouping", value: "none" },
                            { text: "Inside Each Post", value: "post" },
                            { text: "By Creator Root", value: "creator" }
                        ]
                        onValuePicked: function(val) { tabRoot.modal.optGroupFileType = String(val) }
                    }
                }
            }

            GridLayout {
                Layout.fillWidth: true
                columns: tabRoot.isNarrow ? 1 : 2
                columnSpacing: 10
                rowSpacing: 8

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    StyledSwitch {
                        objectName: "layoutSeparateKnownSwitch"
                        checked: tabRoot.modal.optSeparateByKnown
                        accentColor: "#10B981"
                        onToggled: function(val) { tabRoot.modal.optSeparateByKnown = val }
                    }
                    Text {
                        Layout.fillWidth: true
                        text: "Separate Known / Unknown"
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 11
                        color: "#E2E8F0"
                        wrapMode: Text.WordWrap
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    StyledSwitch {
                        objectName: "layoutTagFolderSwitch"
                        checked: tabRoot.modal.optTagFolderMode
                        accentColor: "#10B981"
                        onToggled: function(val) { tabRoot.modal.optTagFolderMode = val }
                    }
                    Text {
                        Layout.fillWidth: true
                        text: "Tag Folder Mode"
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 11
                        color: "#E2E8F0"
                        wrapMode: Text.WordWrap
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    StyledSwitch {
                        objectName: "layoutMangaModeSwitch"
                        checked: tabRoot.modal.optMangaMode
                        accentColor: "#10B981"
                        onToggled: function(val) { tabRoot.modal.optMangaMode = val }
                    }
                    Text {
                        Layout.fillWidth: true
                        text: "Manga Chapter Numbering"
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 11
                        color: "#E2E8F0"
                        wrapMode: Text.WordWrap
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    StyledSwitch {
                        objectName: "layoutSiteInFolderSwitch"
                        checked: tabRoot.modal.optSiteInFolderName
                        accentColor: "#10B981"
                        onToggled: function(val) { tabRoot.modal.optSiteInFolderName = val }
                    }
                    Text {
                        Layout.fillWidth: true
                        text: "Include [service] in Creator Folder"
                        font.family: "Segoe UI, sans-serif"
                        font.pixelSize: 11
                        color: "#E2E8F0"
                        wrapMode: Text.WordWrap
                    }
                }
            }
        }
    }

    // Section 2: File Naming
    Rectangle {
        Layout.fillWidth: true
        implicitHeight: namingCol.implicitHeight + 20
        radius: 8
        color: "#121726"
        border.color: "#1E2638"
        border.width: 1

        ColumnLayout {
            id: namingCol
            anchors.fill: parent
            anchors.margins: 10
            spacing: 9

            Text {
                text: "FILE NAMING (OFFLINE)"
                font.family: "Segoe UI, sans-serif"
                font.pixelSize: 11
                font.weight: 700
                color: "#38BDF8"
            }

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 4
                Text {
                    Layout.fillWidth: true
                    text: "Filename Style"
                    font.family: "Segoe UI, sans-serif"
                    font.pixelSize: 11
                    color: "#CBD5E1"
                }
                StyledComboBox {
                    objectName: "layoutFilenameStyleCombo"
                    Layout.fillWidth: true
                    value: tabRoot.modal.optFilenameStyle
                    model: [
                        { text: "Keep Current Filenames (Only Move Folders)", value: "keep_current" },
                        { text: "Original Filename Only", value: "original" },
                        { text: "Post Title - Original", value: "post_title" },
                        { text: "Date - Post Title - Original", value: "date_post_title" },
                        { text: "Date Numbering (YYYY-MM-DD_001_01)", value: "date_based" },
                        { text: "Global Index + Post Title", value: "post_title_global_numbering" },
                        { text: "Custom Template", value: "custom" }
                    ]
                    onValuePicked: function(val) { tabRoot.modal.optFilenameStyle = String(val) }
                }
                Text {
                    Layout.fillWidth: true
                    visible: tabRoot.modal.optFilenameStyle === "keep_current"
                    text: "Existing filenames stay untouched. Saved download style: " + tabRoot.modal._formatFilenameStyleLabel(tabRoot.modal.currentSavedFilenameStyle)
                    font.family: "Segoe UI, sans-serif"
                    font.pixelSize: 10
                    color: "#64748B"
                    wrapMode: Text.WordWrap
                }
            }

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 4
                visible: tabRoot.modal.optFilenameStyle === "custom"
                Text {
                    Layout.fillWidth: true
                    text: "Custom Filename Template"
                    font.family: "Segoe UI, sans-serif"
                    font.pixelSize: 11
                    color: "#CBD5E1"
                }
                StyledTextField {
                    id: templateField
                    objectName: "layoutFilenameTemplateField"
                    Layout.fillWidth: true
                    placeholderText: "{title} - {orig_name}"
                    onTextEdited: tabRoot.modal.optFilenameTemplate = text
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                enabled: tabRoot.modal.optFilenameStyle !== "keep_current" && tabRoot.modal.optFilenameStyle !== "custom"
                opacity: enabled ? 1.0 : 0.45
                Behavior on opacity { NumberAnimation { duration: 150 } }
                StyledSwitch {
                    objectName: "layoutFileIndexPrefixSwitch"
                    checked: tabRoot.modal.optFileIndexPrefix
                    accentColor: "#38BDF8"
                    onToggled: function(val) { tabRoot.modal.optFileIndexPrefix = val }
                }
                Text {
                    Layout.fillWidth: true
                    text: "Sequential File Index Prefix (001_, 002_, …)"
                    font.family: "Segoe UI, sans-serif"
                    font.pixelSize: 12
                    color: "#E2E8F0"
                    wrapMode: Text.WordWrap
                }
            }

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 4
                Text {
                    Layout.fillWidth: true
                    text: "Remove Words from Filenames & Folders (comma-separated)"
                    font.family: "Segoe UI, sans-serif"
                    font.pixelSize: 11
                    color: "#CBD5E1"
                    wrapMode: Text.WordWrap
                }
                StyledTextField {
                    id: removeWordsField
                    objectName: "layoutRemoveWordsField"
                    Layout.fillWidth: true
                    placeholderText: "e.g. [Patreon], WIP, watermark"
                    onTextEdited: tabRoot.modal.optRemoveWords = text
                }
            }
        }
    }
}
