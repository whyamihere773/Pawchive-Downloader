import QtQuick

// Cloud links in Select Posts: their files have no web address the viewer can open, so a click
// asks the app to fetch that one file into a preview cache, then opens it like any other file.
Item {
    id: cloudRoot
    required property var modal
    property string pendingPath: ""       // the file the user is waiting to see
    property int pendingIndex: -1

    function requestPreview(item, index) {
        if (!modal.bridge || !item) return
        pendingPath = String(item.path || "")
        pendingIndex = index
        modal.streamStatus = modal.tr("cloud_preview_fetching", "Fetching a preview of") + " " + String(item.name || "") + "…"
        modal.bridge.fetchCloudPreview(String(item.postId || ""), pendingPath)
    }

    function _applyLocal(cardId, path, fileUrl) {
        // Remember it on the card's file (so the next click opens at once) …
        for (var i = 0; i < modal.allPosts.length; i++) {
            var post = modal.allPosts[i]
            if (String(post.id) !== cardId || !post.files) continue
            for (var f = 0; f < post.files.length; f++) {
                if (String(post.files[f].path) !== path) continue
                post.files[f].url = fileUrl
                if (post.files[f].media_type === "image") {
                    post.files[f].thumbnail = fileUrl
                    post.files[f].previewUrl = fileUrl
                }
            }
        }
        // … and on the open list of files, if it's that card
        if (!modal.inspectedPost || String(modal.inspectedPost.id) !== cardId) return -1
        for (var k = 0; k < modal.cloudFilesModel.count; k++) {
            if (String(modal.cloudFilesModel.get(k).path) !== path) continue
            modal.cloudFilesModel.setProperty(k, "url", fileUrl)
            if (modal.cloudFilesModel.get(k).media_type === "image") {
                modal.cloudFilesModel.setProperty(k, "thumbnail", fileUrl)
                modal.cloudFilesModel.setProperty(k, "previewUrl", fileUrl)
            }
            return k
        }
        return -1
    }

    Connections {
        target: cloudRoot.modal.bridge
        ignoreUnknownSignals: true
        function onCloudPreviewReady(cardId, path, fileUrl, error) {
            if (error) {
                if (path === cloudRoot.pendingPath) cloudRoot.modal.streamStatus = "⚠️ " + error
                return
            }
            var row = cloudRoot._applyLocal(String(cardId), String(path), String(fileUrl))
            if (path === cloudRoot.pendingPath) {
                cloudRoot.modal.streamStatus = ""
                cloudRoot.pendingPath = ""
                if (row >= 0 && cloudRoot.modal.isOpen) cloudRoot.modal.openLightbox(row)
            }
        }
    }
}
