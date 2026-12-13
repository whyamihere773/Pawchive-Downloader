.pragma library

// Okabe-Ito inspired high-distinction status palettes for color-vision accessibility.
function statusColor(kind, mode) {
    var m = (mode || "none").toLowerCase()
    if (kind === "success") {
        if (m === "deuteranopia" || m === "protanopia") return "#0EA5E9"
        if (m === "tritanopia") return "#14B8A6"
        return "#10B981"
    }
    if (kind === "successHover") {
        if (m === "deuteranopia" || m === "protanopia") return "#0284C7"
        if (m === "tritanopia") return "#0D9488"
        return "#059669"
    }
    if (kind === "warning") {
        if (m === "deuteranopia" || m === "protanopia") return "#FACC15"
        if (m === "tritanopia") return "#F472B6"
        return "#F59E0B"
    }
    if (kind === "warningBg") {
        if (m === "deuteranopia" || m === "protanopia") return "#854D0E"
        if (m === "tritanopia") return "#9D174D"
        return "#D97706"
    }
    if (kind === "danger") {
        if (m === "deuteranopia" || m === "protanopia") return "#EA580C"
        if (m === "tritanopia") return "#E11D48"
        return "#EF4444"
    }
    if (kind === "dangerHover") {
        if (m === "deuteranopia" || m === "protanopia") return "#C2410C"
        if (m === "tritanopia") return "#BE123C"
        return "#DC2626"
    }
    if (kind === "info" || kind === "primary") {
        if (m === "tritanopia") return "#38BDF8"
        return "#38BDF8"
    }
    return "#38BDF8"
}

function statusGlyph(status, isUnimported) {
    if (isUnimported) return "!"
    if (status === "completed") return "✓"
    if (status === "downloading") return "↓"
    if (status === "skipped") return "»"
    if (status === "failed") return "✕"
    if (status === "paused") return "⏸"
    return "•"
}
