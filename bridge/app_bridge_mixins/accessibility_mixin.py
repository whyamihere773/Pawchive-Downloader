"""Modular Accessibility Settings Mixin for AppBridge.

Centralizes all accessibility, motion, readability, input/focus, and sensory
feedback preferences with strict clamping, persistence helpers, and diagnostic logging.
"""

from __future__ import annotations

from typing import Any, Dict

from PySide6.QtCore import QObject, Property, Slot

from bridge.app_bridge_mixins.signals_mixin import AppBridgeSignalsMixin
from core.filter_options import safe_float, safe_int
from core.logger import logger

COLOR_BLIND_MODES = ("none", "deuteranopia", "protanopia", "tritanopia")

ACCESSIBILITY_DEFAULTS: Dict[str, Any] = {
    "smooth_scrolling_enabled": True,
    "scroll_speed_multiplier": 1.0,
    "reduced_motion": False,
    "disable_all_animations": False,
    "disable_autoplay_media": False,
    "high_contrast_mode": False,
    "font_scale": 1.0,
    "console_font_size": 11,
    "console_compact_prefixes": False,
    "color_blind_mode": "none",
    "always_show_scrollbars": False,
    "strong_focus_outlines": False,
    "text_field_select_all_on_focus": True,
    "tooltips_enabled": True,
    "tooltip_delay_ms": 450,
    "confirm_destructive_actions": True,
    "mute_all_sounds": False,
    "visual_completion_banner": True,
    "disable_privacy_blur_anim": False,
}


def normalize_color_blind_mode(val: Any) -> str:
    raw = str(val or "none").strip().lower()
    return raw if raw in COLOR_BLIND_MODES else "none"


def init_accessibility_state(bridge, saved_settings: Dict[str, Any]) -> None:
    """Initialize all accessibility state fields on AppBridge from saved settings."""
    s = saved_settings if isinstance(saved_settings, dict) else {}
    bridge._smooth_scrolling_enabled = bool(s.get("smooth_scrolling_enabled", True))
    bridge._scroll_speed_multiplier = round(max(0.5, min(2.0, safe_float(s.get("scroll_speed_multiplier", 1.0), 1.0))), 2)
    bridge._reduced_motion = bool(s.get("reduced_motion", False))
    bridge._disable_all_animations = bool(s.get("disable_all_animations", False))
    from bridge.animation_controller import GlobalAnimationController
    if not hasattr(bridge, "_animation_controller") or bridge._animation_controller is None:
        bridge._animation_controller = GlobalAnimationController(bridge)
    bridge._animation_controller.set_disabled(bridge._disable_all_animations)
    bridge._disable_autoplay_media = bool(s.get("disable_autoplay_media", False))
    bridge._high_contrast_mode = bool(s.get("high_contrast_mode", False))
    bridge._font_scale = round(max(0.9, min(1.4, safe_float(s.get("font_scale", 1.0), 1.0))), 2)
    bridge._console_font_size = max(9, min(18, safe_int(s.get("console_font_size", 11), 11)))
    bridge._console_compact_prefixes = bool(s.get("console_compact_prefixes", False))
    bridge._color_blind_mode = normalize_color_blind_mode(s.get("color_blind_mode", "none"))
    bridge._always_show_scrollbars = bool(s.get("always_show_scrollbars", False))
    bridge._strong_focus_outlines = bool(s.get("strong_focus_outlines", False))
    bridge._text_field_select_all_on_focus = bool(s.get("text_field_select_all_on_focus", True))
    bridge._tooltips_enabled = bool(s.get("tooltips_enabled", True))
    bridge._tooltip_delay_ms = max(0, min(2000, safe_int(s.get("tooltip_delay_ms", 450), 450)))
    bridge._confirm_destructive_actions = bool(s.get("confirm_destructive_actions", True))
    bridge._mute_all_sounds = bool(s.get("mute_all_sounds", False))
    bridge._visual_completion_banner = bool(s.get("visual_completion_banner", True))
    bridge._disable_privacy_blur_anim = bool(s.get("disable_privacy_blur_anim", False))


class AccessibilityMixin(AppBridgeSignalsMixin):
    """Domain mixin exposing all Accessibility preferences to QML."""

    def accessibility_settings_dict(self) -> Dict[str, Any]:
        return {
            "smooth_scrolling_enabled": bool(getattr(self, "_smooth_scrolling_enabled", True)),
            "scroll_speed_multiplier": float(getattr(self, "_scroll_speed_multiplier", 1.0)),
            "reduced_motion": bool(getattr(self, "_reduced_motion", False)),
            "disable_all_animations": bool(getattr(self, "_disable_all_animations", False)),
            "disable_autoplay_media": bool(getattr(self, "_disable_autoplay_media", False)),
            "high_contrast_mode": bool(getattr(self, "_high_contrast_mode", False)),
            "font_scale": float(getattr(self, "_font_scale", 1.0)),
            "console_font_size": int(getattr(self, "_console_font_size", 11)),
            "console_compact_prefixes": bool(getattr(self, "_console_compact_prefixes", False)),
            "color_blind_mode": str(getattr(self, "_color_blind_mode", "none") or "none"),
            "always_show_scrollbars": bool(getattr(self, "_always_show_scrollbars", False)),
            "strong_focus_outlines": bool(getattr(self, "_strong_focus_outlines", False)),
            "text_field_select_all_on_focus": bool(getattr(self, "_text_field_select_all_on_focus", True)),
            "tooltips_enabled": bool(getattr(self, "_tooltips_enabled", True)),
            "tooltip_delay_ms": int(getattr(self, "_tooltip_delay_ms", 450)),
            "confirm_destructive_actions": bool(getattr(self, "_confirm_destructive_actions", True)),
            "mute_all_sounds": bool(getattr(self, "_mute_all_sounds", False)),
            "visual_completion_banner": bool(getattr(self, "_visual_completion_banner", True)),
            "disable_privacy_blur_anim": bool(getattr(self, "_disable_privacy_blur_anim", False)),
        }

    def _set_a11y_bool(self, attr: str, val: bool, sig, label: str) -> None:
        val_b = bool(val)
        if bool(getattr(self, attr, False)) != val_b:
            setattr(self, attr, val_b)
            sig.emit()
            self.accessibilityChanged.emit()
            logger.info(f"Accessibility: {label} -> {val_b}", category="ui")
            self.scheduleSaveSettings()

    @Property(bool, notify=AppBridgeSignalsMixin.smoothScrollingEnabledChanged)
    def smoothScrollingEnabled(self) -> bool:
        return bool(getattr(self, "_smooth_scrolling_enabled", True))

    @smoothScrollingEnabled.setter
    def smoothScrollingEnabled(self, val: bool):
        self._set_a11y_bool(
            "_smooth_scrolling_enabled", val,
            self.smoothScrollingEnabledChanged, "Smooth scrolling",
        )

    @Property(float, notify=AppBridgeSignalsMixin.scrollSpeedMultiplierChanged)
    def scrollSpeedMultiplier(self) -> float:
        return float(getattr(self, "_scroll_speed_multiplier", 1.0))

    @scrollSpeedMultiplier.setter
    def scrollSpeedMultiplier(self, val: float):
        clamped = round(max(0.5, min(2.0, safe_float(val, 1.0))), 2)
        if abs(float(getattr(self, "_scroll_speed_multiplier", 1.0)) - clamped) >= 0.005:
            self._scroll_speed_multiplier = clamped
            self.scrollSpeedMultiplierChanged.emit()
            self.accessibilityChanged.emit()
            logger.info(f"Accessibility: Scroll speed multiplier -> {clamped:.2f}x", category="ui")
            self.scheduleSaveSettings()

    @Property(bool, notify=AppBridgeSignalsMixin.reducedMotionChanged)
    def reducedMotion(self) -> bool:
        return bool(getattr(self, "_reduced_motion", False))

    @reducedMotion.setter
    def reducedMotion(self, val: bool):
        self._set_a11y_bool("_reduced_motion", val, self.reducedMotionChanged, "Reduced motion")

    @Property(bool, notify=AppBridgeSignalsMixin.disableAllAnimationsChanged)
    def disableAllAnimations(self) -> bool:
        return bool(getattr(self, "_disable_all_animations", False))

    @disableAllAnimations.setter
    def disableAllAnimations(self, val: bool):
        self._set_a11y_bool(
            "_disable_all_animations", val,
            self.disableAllAnimationsChanged, "Disable all animations",
        )
        ctrl = getattr(self, "_animation_controller", None)
        if ctrl is not None:
            ctrl.set_disabled(bool(val))

    def attach_qml_engine(self, engine) -> None:
        """Attach the QQmlApplicationEngine so GlobalAnimationController can manage all QML animations."""
        ctrl = getattr(self, "_animation_controller", None)
        if ctrl is not None:
            ctrl.attach_engine(engine)

    def attach_qml_root(self, root_obj) -> None:
        """Attach an individual QML root QObject (useful for QQuickView windows and tests)."""
        ctrl = getattr(self, "_animation_controller", None)
        if ctrl is not None:
            ctrl.attach_root(root_obj)

    @Slot()
    def syncDisabledAnimations(self) -> None:
        """Fast sub-millisecond sync for active ListView/GridView delegates & Overlays."""
        if bool(getattr(self, "_disable_all_animations", False)):
            ctrl = getattr(self, "_animation_controller", None)
            if ctrl is not None:
                ctrl.sweep_dynamic_containers()

    @Slot("QVariant")
    def syncDisabledAnimationsFor(self, obj) -> None:
        """Synchronously silence animations inside a newly loaded QML tab/Loader item (~1-5ms)."""
        if bool(getattr(self, "_disable_all_animations", False)) and isinstance(obj, QObject):
            ctrl = getattr(self, "_animation_controller", None)
            if ctrl is not None:
                ctrl.sweep_object(obj)

    @Property(bool, notify=AppBridgeSignalsMixin.disableAutoplayMediaChanged)
    def disableAutoplayMedia(self) -> bool:
        return bool(getattr(self, "_disable_autoplay_media", False))

    @disableAutoplayMedia.setter
    def disableAutoplayMedia(self, val: bool):
        self._set_a11y_bool(
            "_disable_autoplay_media", val,
            self.disableAutoplayMediaChanged, "Disable auto-playing media",
        )

    @Property(bool, notify=AppBridgeSignalsMixin.highContrastModeChanged)
    def highContrastMode(self) -> bool:
        return bool(getattr(self, "_high_contrast_mode", False))

    @highContrastMode.setter
    def highContrastMode(self, val: bool):
        self._set_a11y_bool(
            "_high_contrast_mode", val,
            self.highContrastModeChanged, "High-contrast mode",
        )

    @Property(float, notify=AppBridgeSignalsMixin.fontScaleChanged)
    def fontScale(self) -> float:
        return float(getattr(self, "_font_scale", 1.0))

    @fontScale.setter
    def fontScale(self, val: float):
        clamped = round(max(0.9, min(1.4, safe_float(val, 1.0))), 2)
        if abs(float(getattr(self, "_font_scale", 1.0)) - clamped) >= 0.005:
            self._font_scale = clamped
            self.fontScaleChanged.emit()
            self.accessibilityChanged.emit()
            logger.info(f"Accessibility: Text size multiplier -> {int(round(clamped * 100))}%", category="ui")
            self.scheduleSaveSettings()

    @Property(int, notify=AppBridgeSignalsMixin.consoleFontSizeChanged)
    def consoleFontSize(self) -> int:
        return int(getattr(self, "_console_font_size", 11))

    @consoleFontSize.setter
    def consoleFontSize(self, val: int):
        clamped = max(9, min(18, safe_int(val, 11)))
        if int(getattr(self, "_console_font_size", 11)) != clamped:
            self._console_font_size = clamped
            self.consoleFontSizeChanged.emit()
            self.accessibilityChanged.emit()
            logger.info(f"Accessibility: Console font size -> {clamped}px", category="ui")
            self.scheduleSaveSettings()

    @Property(bool, notify=AppBridgeSignalsMixin.consoleCompactPrefixesChanged)
    def consoleCompactPrefixes(self) -> bool:
        return bool(getattr(self, "_console_compact_prefixes", False))

    @consoleCompactPrefixes.setter
    def consoleCompactPrefixes(self, val: bool):
        self._set_a11y_bool(
            "_console_compact_prefixes", val,
            self.consoleCompactPrefixesChanged, "Compact console prefixes",
        )

    @Property(str, notify=AppBridgeSignalsMixin.colorBlindModeChanged)
    def colorBlindMode(self) -> str:
        return str(getattr(self, "_color_blind_mode", "none") or "none")

    @colorBlindMode.setter
    def colorBlindMode(self, val: str):
        norm = normalize_color_blind_mode(val)
        if str(getattr(self, "_color_blind_mode", "none") or "none") != norm:
            self._color_blind_mode = norm
            self.colorBlindModeChanged.emit()
            self.accessibilityChanged.emit()
            logger.info(f"Accessibility: Color-blind palette -> {norm}", category="ui")
            self.scheduleSaveSettings()

    @Property(bool, notify=AppBridgeSignalsMixin.alwaysShowScrollbarsChanged)
    def alwaysShowScrollbars(self) -> bool:
        return bool(getattr(self, "_always_show_scrollbars", False))

    @alwaysShowScrollbars.setter
    def alwaysShowScrollbars(self, val: bool):
        self._set_a11y_bool(
            "_always_show_scrollbars", val,
            self.alwaysShowScrollbarsChanged, "Always-visible scrollbars",
        )

    @Property(bool, notify=AppBridgeSignalsMixin.strongFocusOutlinesChanged)
    def strongFocusOutlines(self) -> bool:
        return bool(getattr(self, "_strong_focus_outlines", False))

    @strongFocusOutlines.setter
    def strongFocusOutlines(self, val: bool):
        self._set_a11y_bool(
            "_strong_focus_outlines", val,
            self.strongFocusOutlinesChanged, "Stronger keyboard focus outlines",
        )

    @Property(bool, notify=AppBridgeSignalsMixin.textFieldSelectAllOnFocusChanged)
    def textFieldSelectAllOnFocus(self) -> bool:
        return bool(getattr(self, "_text_field_select_all_on_focus", True))

    @textFieldSelectAllOnFocus.setter
    def textFieldSelectAllOnFocus(self, val: bool):
        self._set_a11y_bool(
            "_text_field_select_all_on_focus", val,
            self.textFieldSelectAllOnFocusChanged, "Click-to-select-all on text fields",
        )

    @Property(bool, notify=AppBridgeSignalsMixin.tooltipsEnabledChanged)
    def tooltipsEnabled(self) -> bool:
        return bool(getattr(self, "_tooltips_enabled", True))

    @tooltipsEnabled.setter
    def tooltipsEnabled(self, val: bool):
        self._set_a11y_bool(
            "_tooltips_enabled", val,
            self.tooltipsEnabledChanged, "Hover tooltips",
        )

    @Property(int, notify=AppBridgeSignalsMixin.tooltipDelayMsChanged)
    def tooltipDelayMs(self) -> int:
        return int(getattr(self, "_tooltip_delay_ms", 450))

    @tooltipDelayMs.setter
    def tooltipDelayMs(self, val: int):
        clamped = max(0, min(2000, safe_int(val, 450)))
        if int(getattr(self, "_tooltip_delay_ms", 450)) != clamped:
            self._tooltip_delay_ms = clamped
            self.tooltipDelayMsChanged.emit()
            self.accessibilityChanged.emit()
            logger.info(f"Accessibility: Tooltip delay -> {clamped}ms", category="ui")
            self.scheduleSaveSettings()

    @Property(bool, notify=AppBridgeSignalsMixin.confirmDestructiveActionsChanged)
    def confirmDestructiveActions(self) -> bool:
        return bool(getattr(self, "_confirm_destructive_actions", True))

    @confirmDestructiveActions.setter
    def confirmDestructiveActions(self, val: bool):
        self._set_a11y_bool(
            "_confirm_destructive_actions", val,
            self.confirmDestructiveActionsChanged, "Confirm destructive actions",
        )

    @Property(bool, notify=AppBridgeSignalsMixin.muteAllSoundsChanged)
    def muteAllSounds(self) -> bool:
        return bool(getattr(self, "_mute_all_sounds", False))

    @muteAllSounds.setter
    def muteAllSounds(self, val: bool):
        self._set_a11y_bool(
            "_mute_all_sounds", val,
            self.muteAllSoundsChanged, "Mute all app sounds",
        )

    @Property(bool, notify=AppBridgeSignalsMixin.visualCompletionBannerChanged)
    def visualCompletionBanner(self) -> bool:
        return bool(getattr(self, "_visual_completion_banner", True))

    @visualCompletionBanner.setter
    def visualCompletionBanner(self, val: bool):
        self._set_a11y_bool(
            "_visual_completion_banner", val,
            self.visualCompletionBannerChanged, "Visual completion banner",
        )

    @Property(bool, notify=AppBridgeSignalsMixin.disablePrivacyBlurAnimChanged)
    def disablePrivacyBlurAnim(self) -> bool:
        return bool(getattr(self, "_disable_privacy_blur_anim", False))

    @disablePrivacyBlurAnim.setter
    def disablePrivacyBlurAnim(self, val: bool):
        self._set_a11y_bool(
            "_disable_privacy_blur_anim", val,
            self.disablePrivacyBlurAnimChanged, "Instant privacy shield",
        )

    @Slot()
    def resetAccessibilityDefaults(self):
        """Restore all Accessibility preferences to their default values."""
        self.smoothScrollingEnabled = True
        self.scrollSpeedMultiplier = 1.0
        self.reducedMotion = False
        self.disableAllAnimations = False
        self.disableAutoplayMedia = False
        self.highContrastMode = False
        self.fontScale = 1.0
        self.consoleFontSize = 11
        self.consoleCompactPrefixes = False
        self.colorBlindMode = "none"
        self.alwaysShowScrollbars = False
        self.strongFocusOutlines = False
        self.textFieldSelectAllOnFocus = True
        self.tooltipsEnabled = True
        self.tooltipDelayMs = 450
        self.confirmDestructiveActions = True
        self.muteAllSounds = False
        self.visualCompletionBanner = True
        self.disablePrivacyBlurAnim = False
        logger.info("Accessibility: Reset all accessibility preferences to defaults.", category="ui")
