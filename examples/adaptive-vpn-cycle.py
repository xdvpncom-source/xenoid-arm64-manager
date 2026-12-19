"""One VPN QA cycle; the panel repeats this file while repeat_count is zero.

Each device resolves the APK assigned to it by the panel. Devices without an
assignment are not queued. No app is selected from the current foreground window.
"""

import math
import hashlib
import json
import random
import re
import signal
import time
import uuid
from xenoid_device import Device

RUN_SETTINGS = {
    "repeat_count": 0, "initial_delay": 0, "timeout": 0, "interval": 0,
    "command_timeout": 60, "verify_apk": True,
}
# With both DISPLAY values None, inherit the central panel resource/profile
# settings. Explicit values retain the earlier per-script override behavior:
# "minimum" uses the values below; 1 restores native; numeric scales use Physical.
DISPLAY_SCALE = None                  # None inherits current panel/profile dimensions.
MIN_DISPLAY_SIDE = 200
MIN_DISPLAY_DPI = 72
DISPLAY_FPS = None                    # None inherits panel FPS; 0 explicitly restores native FPS.
DISPLAY_SETUP_TIMEOUT = 180            # Initial native FPS setup may restart Android graphics.
START_WAIT_SECONDS = (0, 0)             # Legacy setting; adaptive readiness replaces the fixed dwell.
COLD_START_APP = True                  # Close a surviving app/VPN session before each launch; preserve app data.
AFTER_AD_WAIT_SECONDS = 0              # Legacy setting; no unconditional post-ad hold.
CONNECTED_QUIET_SECONDS = 5            # Catch late same-window popups after verified connection.
CONNECTED_ROUTE_POLL_SECONDS = 5       # No Connect replay while awaiting the assigned route.
CONNECTED_WAIT_SECONDS = 0             # Optional extra seconds added to the post-permission dwell.
POLL_SECONDS = 2
UI_INSPECTION_PRIORITY = 0             # None uses the runtime's default UI reader priority.
UI_ALL_WINDOWS = True                 # Read real WebView Close nodes and observed navigation controls.
CRASH_POLL_SECONDS = 5
CRASH_FALLBACK_SECONDS = 30
# Idle waits use cheap focus reads between full UI inspections. Full reads still
# happen periodically: an in-app overlay may not change Android's focused window.
IDLE_FOCUS_POLL_SECONDS = 5
IDLE_UI_MIN_SECONDS = 2
IDLE_UI_MAX_SECONDS = 10
PASSIVE_WAIT_PERIODIC_UI = False       # Legacy wait setting; adaptive readiness always enables periodic UI reads.
ACTION_COOLDOWN_SECONDS = 2
AD_READY_SECONDS = 180
AD_STATE_POLL_SECONDS = 5              # Active ad stage only; avoid repeatedly dumping an unchanged ad.
AD_COUNTDOWN_RECHECK_SECONDS = 15      # Known timers may sleep longer, capped for new Close controls.
AD_FINAL_READY_VERIFY_SECONDS = 30    # One read-only confirmation if the app becomes clear at the deadline.
AD_SLOW_READ_VERIFY_MAX_SECONDS = 120 # Cap the extra read-only allowance for a slow UI reader.
AD_PROGRESS_WAIT_SECONDS = 60          # Unknown progress budget; 0 disables this cutoff.
AD_PROGRESS_STALL_SECONDS = 30         # Unchanged countdown/progress; 0 disables this cutoff.
AD_COUNTDOWN_TOP_FRACTION = .35         # Unlabelled countdowns are only recognized above the ad.
AD_LIST_CLICKABLE_CONTROLS = True       # List observed controls when the ad UI changes.
AD_CONTROL_LOG_INTERVAL_SECONDS = 10   # Changed inventories may be logged this often; 0 logs every change.
DIALOG_READY_SECONDS = 240
CONNECT_READY_SECONDS = 180
VPN_READY_SECONDS = 180
CONNECT_RENDER_SECONDS = 6             # Leave the initial focus transfer free of UI hierarchy reads.
VPN_ROUTE_GRACE_SECONDS = 45           # Allow the VPN service to finish connecting, without another Connect.
VPN_ROUTE_POLL_SECONDS = 10
VPN_ROUTE_VIEW_SECONDS = 15            # Confirm a recovered route and its foreground before cleanup.
POST_ACTION_QUIET_SECONDS = 2
CONTINUE_AFTER_CYCLE_ERROR = True
FAILED_CYCLE_BACKOFF_SECONDS = 15
# The host timeout is terminal. A retryable application deadline belongs to
# this one-shot process. Do not accumulate a second interval after a timeout.
ATTEMPT_TIMEOUT_SECONDS = 300
RETRY_EXIT_CODE = 75
LICENSE_BLOCKED_EXIT_CODE = 78
PLAY_LICENSE_ACTIVITY = "com.pairip.licensecheck.LicenseActivity"
PLAY_LICENSE_WAIT_SECONDS = 60          # Passive wait only, still inside the app deadline.
DISMISS_ANDROID_CRASH_DIALOGS = True
# Draw once after a successful app cycle and cleanup. A matching draw runs the
# official Xenoid identity regeneration, including its Android soft restart.
REGENERATE_ENABLED = True
REGENERATE_RANDOM_RANGE = (1, 10)
REGENERATE_TRIGGER = 5
REGENERATE_TIMEOUT = 0                 # 0 waits without a setup deadline.
REGENERATE_RETRY_SECONDS = 15
# Clear only these packages' CACHE after a committed native regeneration.
# An empty tuple disables this phase. Add "com.android.vending" only if needed.
GOOGLE_CACHE_PACKAGES = ("com.google.android.gms", "com.google.android.gsf")
GOOGLE_CACHE_USER = "current"
GOOGLE_CACHE_TIMEOUT = 0               # 0 waits without a cache-clear deadline.
GOOGLE_CACHE_RETRY_SECONDS = 15
GOOGLE_DATA_RESET_ENABLED = True
GOOGLE_DATA_PACKAGES = ("com.google.android.gms", "com.google.android.gsf")
GOOGLE_RESET_DELAY_SECONDS = 2         # Cache -> data clear -> microG registration; also between package clears.
GOOGLE_RESET_TIMEOUT = 0               # 0 permits retries without an operation deadline.
# Real Android user settings, selected once per committed GEN. Set None to stop
# rotating them, then run restore-device-region.py to restore each baseline.
# Optional "regions" overrides the four US regional presets. The same pinned
# choice goes through official GEN to align the SIM/carrier with US settings.
UI_PREFERENCES = {"enabled": True, "font_scales": [0.85, 1.0, 1.15], "night_modes": [1, 2],
                  "native_location": {"country": "US", "randomize_carrier": True}}

# Explicit resource IDs or labels can be added here for a particular APK.
# Example: ({"resource_id": "com.example.vpn:id/ad_close"},)
AD_CLOSE_SELECTORS = ()
TERMS_CLOSE_SELECTORS = ()
CONNECT_SELECTORS = ()
CONNECT_POSITION = None               # Optional explicit (x, y); otherwise an observed Connect control is required.
TAP_BACKEND = "native"                 # Retained setting; this scenario accepts official native input only.
GEOMETRIC_AD_CLOSE = False             # An anonymous corner can be an ad click-through, not Close.
TERMS_BACK_FALLBACK = False            # Legacy setting; use an observed close control, never an ADB key.
AD_LANDING_PACKAGES = ("com.android.vending",)  # Explicit destinations allowed after a recorded ad-close tap.
AD_LANDING_REQUIRE_OBSERVED_AD = False # After acknowledged Connect, allow one observed Back from configured stores if a fast redirect was missed.
AD_LANDING_RETURN_LIMIT = 1            # Tap only an observed native Android Back control.
AD_LANDING_ORIGIN_BACK_LIMIT = 1       # After store Back, dismiss only the same originating ad.
AD_MISSING_CLOSE_BACK_SECONDS = 15     # Grace after acknowledged Connect when a real AdActivity exposes no Close.
AD_MISSING_CLOSE_BACK_LIMIT = 1        # Per semantic ad state, using only an observed native Back control.
AD_NAV_SNAPSHOT_MAX_SECONDS = 5       # Client receipt age; broker independently checks its one-shot offer.
AD_READ_RESERVE_SECONDS = 150         # Total extra time only for confirmed pre-input failures, per ad phase.
AD_RECOVERY_VERIFY_SECONDS = 60       # One post-Back verification allowance; 0 adds no allowance.
AD_LANDING_PROVENANCE_SECONDS = 120    # A store already foreground before an ad click is not recovered.
AD_SAME_TARGET_ATTEMPT_LIMIT = 2        # Do not keep clicking an unchanged accessibility target.
AD_SKIP_SAME_STATE_ATTEMPT_LIMIT = 1    # Wait for a changed screen after Skip; 0 disables this limit.
AD_ACTIVITY_HINTS = ("AdActivity", "Interstitial", "RewardedAd", "RewardedVideo", "AdUnitActivity")
AD_ACTIVITY_NAMESPACE_PREFIXES = (
    "com.google.android.gms.ads.", "com.applovin.", "com.unity3d.services.ads.",
    "com.mbridge.", "com.bytedance.sdk.openadsdk.", "com.ironsource.", "com.vungle.", "com.chartboost.",
)

CLOSE_WORDS = {"close", "close ad", "close advertisement", "close button", "dismiss",
               "dismiss ad", "skip ad", "بستن", "بستن تبلیغ", "بستن آگهی", "رد کردن تبلیغ"}
CLOSE_IDS = {"close", "close_button", "ad_close", "ad_close_button", "close_ad_button",
             "interstitial_close_button", "close_ad", "closebutton", "skip_ad", "skip_button"}
# Some WebView accessibility IDs do not preserve word separators or camel case.
# Match complete IDs only; arbitrary substrings such as "disclose" are not Close.
AD_PACKED_CLOSE_IDS = {"adclose", "adclosebutton", "closead", "closeadbutton", "closebtn",
                       "dismissbtn", "dismissbutton", "mraidclose", "mraidclosebutton"}
CLOSE_SYMBOLS = {"×", "✕", "✖", "x"}
CLOSE_ACTION_TOKENS = {"close", "dismiss", "skip", "بستن", "ببند", "ببندید"}
CLOSE_LABEL_TOKENS = CLOSE_ACTION_TOKENS | {
    "ad", "ads", "advert", "advertisement", "advertisements", "advertising", "interstitial",
    "video", "rewarded", "reward", "fullscreen", "full", "screen", "end", "card", "endcard",
    "this", "the", "current", "a", "an", "to", "tap", "click", "press", "please", "now",
    "button", "btn", "icon", "image", "view", "popup", "pop", "up", "dialog", "window",
    "admob", "google", "gms", "unity", "unityads", "applovin", "mbridge", "pangle",
    "تبلیغ", "تبلیغات", "آگهی", "این", "را", "کردن", "شدن", "رد", "عبور", "گذشتن", "از", "دکمه",
}
CLOSE_REJECT_TOKENS = {
    "buy", "purchase", "shop", "install", "download", "get", "learn", "more", "open", "visit",
    "claim", "subscribe", "register", "login", "account", "delete", "share", "rate",
    "closed",
    "mute", "unmute", "sound", "audio", "volume", "play", "pause", "replay", "report", "feedback",
    "not", "no", "never", "cannot", "cant", "dont", "disabled", "unavailable", "locked",
    "wait", "waiting", "soon", "remaining", "after",
    "خرید", "نصب", "دانلود", "دریافت", "بیشتر", "صدا", "بیصدا",
    "نبند", "نبندید", "نشود", "نمی", "نیست", "غیرفعال", "انتظار", "بعد", "پس", "مانده",
}
AD_CLOSE_INFO_TOKENS = {"adchoices", "choices", "choice", "info", "information", "about", "privacy", "policy",
                        "disclosure", "اطلاعات", "حریم"}
GEOMETRIC_CLOSE_LABELS = {"button", "imagebutton", "image button", "image", "icon", "view"}
TERMS_WORDS = {"terms of service", "terms and conditions", "privacy policy", "data collection disclosure",
               "قوانین", "شرایط استفاده", "سیاست حریم خصوصی", "شفافیت جمع آوری داده"}
DISCONNECTED_WORDS = {"disconnected", "not connected", "vpn disconnected", "متصل نیستید"}
CONNECT_WORDS = {"connect", "اتصال", "وصل شدن"}
LOADING_DIALOG_WORDS = {"refreshing server list", "please wait while the app fetches enough servers",
                        "almost ready to connect"}
NOTIFICATION_PACKAGES = {"com.android.permissioncontroller", "com.google.android.permissioncontroller",
                         "com.android.packageinstaller", "com.google.android.packageinstaller"}
VPN_PACKAGE = "com.android.vpndialogs"
VPN_CONFIRM = VPN_PACKAGE + "/com.android.vpndialogs.ConfirmDialog"
VPN_SNAPSHOT_MAX_SECONDS = 5
CRASH_CLOSE_IDS = {"android:id/aerr_close", "android:id/aerr_close_button"}
CRASH_WORDS = {"keeps stopping", "has stopped", "isn't responding", "is not responding",
               "متوقف شده", "متوقف می شود", "پاسخ نمی دهد"}
CRASH_CLOSE_WORDS = {"close app", "force close", "بستن برنامه", "توقف اجباری"}
SYSTEM_DIALOG_PACKAGES = {"android", "com.android.systemui"}
CRASH_FOCUS_COMMAND = ["shell", "dumpsys window displays | grep -E 'mCurrentFocus=|mFocusedApp='"]
CRASH_FOCUS_HINTS = {"application error", "application not responding", "apperrordialog",
                     "appnotrespondingdialog", "keeps stopping", "has stopped"}


def normalized(value):
    return " ".join(str(value).replace("\u200c", " ").split()).casefold()


def labels(control):
    return {normalized(control.get(key, "")) for key in ("text", "content_desc")} - {""}


def vpn_request_matches(activities, package, uid, user, display):
    """Match the resumed system activity to its own history entry and launching app."""
    sections = re.split(r"(?m)^[ \t]*Display #(\d+) \(activities from top to bottom\):[ \t]*$", activities)
    matches = [body for number, body in zip(sections[1::2], sections[2::2]) if number == str(display)]
    if len(matches) != 1:
        return False
    body = matches[0]
    resumed = re.findall(r"(?m)^[ \t]*(?:topResumedActivity|mResumedActivity)[ \t]*[:=][ \t]*(.*)$", body)
    component = r"com\.android\.vpndialogs/(?:com\.android\.vpndialogs)?\.ConfirmDialog"
    marker = re.compile(r"ActivityRecord\{([a-fA-F0-9]+) u" + str(user) + " " + component + r"\}? t(\d+)\b")
    active = [marker.match(line) for line in resumed]
    if not active or not all(active) or len({entry.groups() for entry in active}) != 1:
        return False
    # The activity token is not the WindowManager token in the UI snapshot.
    history = re.split(r"(?m)^[ \t]*\*?[ \t]*Hist[ \t]+#\d+:[ \t]*", body)[1:]
    records = [part for part in history if (match := marker.match(part)) and match.groups() == active[0].groups()]
    if len(records) != 1:
        return False
    record = records[0]
    launch = re.findall(r"(?m)^[ \t]*launchedFromUid=(\d+) launchedFromPackage=(\S+)([^\n]*)$", record)
    if len(launch) != 1 or launch[0][:2] != (str(uid), package):
        return False
    users = re.findall(r"\buserId=(\d+)\b", launch[0][2])
    # resultTo is the old result receiver, not the current dialog. Android can
    # retain its ActivityRecord with "t-1 f" after the original task closed.
    # Only use it to detect a conflicting user or package. Its task is immaterial.
    receivers = re.findall(r"(?m)^[ \t]*resultTo=(.*)$", record)
    if receivers and (len(receivers) != 1 or not re.match(
            r"ActivityRecord\{[a-fA-F0-9]+ u" + str(user) + " " + re.escape(package)
            + r"/[.\w$]+(?=\}|\s|$)", receivers[0])):
        return False
    return users == [str(user)] or (not users and bool(receivers))


def close_tokens(value):
    value = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", str(value))
    value = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", value)
    value = normalized(value.replace("'", "").replace("’", "")).replace("ي", "ی").replace("ك", "ک")
    return set(re.findall(r"[^\W\d_]+|\d+", value, re.UNICODE))


def close_rejected(control, *, ad=False):
    values = [control.get(key, "") for key in ("text", "content_desc")]
    tokens = set().union(*(close_tokens(value) for value in values))
    if ad:
        tokens |= close_tokens(control.get("resource_id", "").rsplit("/", 1)[-1])
    # A close-like ID cannot override a CTA, negation or an unfinished countdown.
    return (bool(tokens & (CLOSE_REJECT_TOKENS | (AD_CLOSE_INFO_TOKENS if ad else set())))
            or any(int(number) > 0 for value in values for number in re.findall(r"\d+", str(value))))


def semantic_close_label(control):
    for field in ("text", "content_desc"):
        tokens = close_tokens(control.get(field, ""))
        action = bool(tokens & CLOSE_ACTION_TOKENS) or (
            bool(tokens & {"رد", "عبور", "گذشتن"}) and bool(tokens & {"تبلیغ", "تبلیغات", "آگهی"}))
        if action and all(token in CLOSE_LABEL_TOKENS or token.isdecimal() and int(token) == 0 for token in tokens):
            return True
    return False


def ad_action_kind(control):
    """Skipping a video is an intermediate step, distinct from closing its ad."""
    words = set().union(*(close_tokens(control.get(field, ""))
                          for field in ("text", "content_desc")))
    if (words & {"close", "dismiss", "بستن", "ببند", "ببندید"}
            or labels(control) & CLOSE_SYMBOLS):
        return "close"
    if words & {"skip", "رد", "عبور", "گذشتن"}:
        return "skip"
    identifier = close_tokens(control.get("resource_id", "").rsplit("/", 1)[-1])
    return "skip" if "skip" in identifier else "close"


def conflicting_ad_label(control):
    """Reject the entire choice when even one label describes another action."""
    for field in ("text", "content_desc"):
        value = control.get(field, "")
        if value is None:
            continue
        if not isinstance(value, str):
            return True
        label = normalized(value)
        if not label or label in CLOSE_SYMBOLS or label in CLOSE_WORDS:
            continue
        if semantic_close_label({"text": label}):
            continue
        if re.fullmatch(r"(?:close|skip|dismiss)(?: ad)?\s*(?:in|after)?\s*\(?0\)?\s*(?:s|sec|seconds?)?", label):
            continue
        return True
    return False


def unsafe_dismissal(window, selected):
    """Veto contradictory hit targets at selection and again before input."""
    if (not selected or not bounds(selected) or conflicting_ad_label(selected)
            or selected.get("package", window.get("package")) != window.get("package")
            or selected.get("display_id", window.get("display_id")) != window.get("display_id")
            or selected.get("window_active") is False or selected.get("window_focused") is False
            or selected.get("window_type") not in (None, "TYPE_APPLICATION")):
        return True
    x, y = center(bounds(selected))
    for other in window.get("controls", ()):
        box = bounds(other)
        if not box or not (box[0] <= x < box[2] and box[1] <= y < box[3]):
            continue
        if any(other.get(key, selected.get(key)) != selected.get(key)
               for key in ("package", "window_id", "display_id")):
            return True
        if (close_tokens(other.get("resource_id", "").rsplit("/", 1)[-1])
                & (CLOSE_REJECT_TOKENS | AD_CLOSE_INFO_TOKENS | {"continue", "next", "cta"})):
            return True
        # A non-actionable screen title such as "Advertisement" describes
        # the container. A nested CTA or clickable overlay still blocks input.
        left, top, right, bottom = bounds(selected)
        if (other.get("clickable") is False and not other.get("text")
                and other.get("class_name") == "android.widget.FrameLayout"
                and box[0] <= left and box[1] <= top and box[2] >= right and box[3] >= bottom
                and box != bounds(selected) and not close_rejected(other, ad=True)
                and labels(other) in ({"advertisement"}, {"تبلیغ"}, {"test ad"})):
            continue
        if (other.get("clickable") is False and labels(other) == {"0"}
                and other.get("resource_id", "").endswith(":id/timer")):
            continue
        if conflicting_ad_label(other):
            return True
    return False


def bounds(control):
    box = control.get("bounds")
    if (isinstance(box, (tuple, list)) and len(box) == 4
            and all(isinstance(value, (int, float)) for value in box)
            and box[2] > box[0] and box[3] > box[1]):
        return tuple(box)
    return None


def center(box):
    return int((box[0] + box[2]) / 2), int((box[1] + box[3]) / 2)


def matches(control, selector):
    for key, value in selector.items():
        actual = control.get(key, "")
        if key == "resource_id" and ":" not in value:
            actual = str(actual).rsplit(":id/", 1)[-1]
        if key in {"text", "content_desc"}:
            actual, value = normalized(actual), normalized(value)
        if actual != value:
            return False
    return True


def choose_unique(scored):
    if not scored:
        return None
    highest = max(score for score, _ in scored)
    unique = {bounds(control): control for score, control in scored if score == highest}
    unique.pop(None, None)
    return next(iter(unique.values())) if len(unique) == 1 else None


def choose_ad_close(scored, window):
    """Collapse nested accessibility representations of one observed button.

    No geometric corner guessing: every candidate already has Close semantics.
    Distinct buttons, windows, equal-size overlaps and anonymous parents remain
    ambiguous. A chosen actionable point must lie in every candidate rectangle.
    """
    # A real Close label outranks Skip even when Skip has a resource ID.
    closing = [(score, control) for score, control in scored if ad_action_kind(control) == "close"]
    scored = closing or scored
    selected = choose_unique(scored)
    if selected is not None or not scored:
        return selected
    highest = max(score for score, _ in scored)
    candidates = [control for score, control in scored if score == highest]
    identities = {(control.get("package"), control.get("window_id"), control.get("display_id"))
                  for control in candidates}
    if (len(identities) != 1 or any(type(control.get("window_id")) is not int
                                  or type(control.get("display_id")) is not int
                                  for control in candidates)):
        return None
    # A test interstitial can expose its own native Close alongside generic
    # WebView "Close" nodes. Only one exact native role in the same app window
    # resolves that tie. A second native button or any other label stays ambiguous.
    native = [c for c in candidates if c.get("class_name") == "android.widget.ImageButton"
              and c.get("clickable") is True
              and normalized(c.get("content_desc", "")) == "interstitial close button"]
    if native and is_ad_activity(window):
        if (len(native) != 1 or window.get("stable") is not True or window.get("truncated")
                or native[0].get("package") != window.get("package")
                or native[0]["display_id"] != window.get("display_id")
                or any(c is not native[0] and labels(c) != {"close"} for c in candidates)):
            return None
        return native[0]
    boxes = {bounds(control) for control in candidates}
    nested = [control for control in candidates if control.get("clickable") is True
              and all(box[0] <= bounds(control)[0] < bounds(control)[2] <= box[2]
                      and box[1] <= bounds(control)[1] < bounds(control)[3] <= box[3]
                      for box in boxes)]
    return choose_unique([(1, control) for control in nested])


def controls(window):
    return [control for control in window.get("controls", ())
            if control.get("enabled", False) and bounds(control)]


def application_hierarchy_missing(window):
    """A stable WM focus is not proof of an active app accessibility window."""
    proof = window.get("focus_observation")
    if isinstance(proof, dict) and proof.get("schema") == "xenoid.wm-focus-observation/v1":
        return proof.get("hierarchy_state") in {"partial_application_window_missing", "partial_application_root_missing",
                                                "partial_application_owner_mismatch"}
    # Preserve old single-hierarchy consumers; a nonempty all-window result can
    # still explicitly prove that it contains no active application window.
    windows = window.get("windows")
    return bool(windows) and not any(item.get("window_type") == "TYPE_APPLICATION" and
        (item.get("window_active") is True or item.get("window_focused") is True) for item in windows)


def explicit_control(window, selectors):
    for selector in selectors:
        selected = choose_unique([(1, control) for control in controls(window) if matches(control, selector)])
        if selected:
            return selected
    return None


def text_contains(window, needles):
    return any(needle in value for control in window.get("controls", ())
               for value in labels(control) for needle in needles)


class PlayLicenseRequired(Exception):
    """Block this attempt without closing the licensing UI or clearing app data."""


def is_play_license(window):
    # The license activity runs inside the assigned package. Its Close button
    # finishes the entire app task. Never treat it as a dismissible popup.
    if not isinstance(window, dict):
        return False
    for source in (window, window.get("focus_observation")):
        if isinstance(source, dict) and str(source.get("component", "")).partition("/")[2] == PLAY_LICENSE_ACTIVITY:
            return True
    return False


def license_in_focus(focus):
    return bool(re.search(r"(?m)^[ \t]*m(?:CurrentFocus|FocusedApp)=[^\n]*/"
                          + re.escape(PLAY_LICENSE_ACTIVITY) + r"(?=[\s}]|$)", str(focus)))


def is_crash_dialog(window):
    if any(control.get("resource_id", "") in CRASH_CLOSE_IDS
           for control in window.get("controls", ())):
        return True
    # Text fallback is limited to a platform crash window or a named Bluetooth crash.
    # A webpage mentioning a crash must not be treated as Android's error dialog.
    crash_text = text_contains(window, CRASH_WORDS)
    platform = window.get("package") in SYSTEM_DIALOG_PACKAGES | {"com.android.bluetooth"}
    bluetooth = text_contains(window, {"bluetooth", "بلوتوث"})
    native_controls = any(control.get("resource_id", "").startswith("android:id/")
                          for control in window.get("controls", ()))
    return crash_text and (platform or (bluetooth and native_controls)) and text_contains(window, CRASH_CLOSE_WORDS)


def ump_consent_groups(window):
    """Recognize the observed consent sheet, never a general privacy footer."""
    if window.get("stable") is not True:
        return ()
    groups = {}
    for control in window.get("controls", ()):
        if (not bounds(control) or control.get("window_active") is False or control.get("window_focused") is False
                or control.get("package", window.get("package")) != window.get("package")):
            continue
        key = (control.get("package", window.get("package")),
               control.get("window_id"), control.get("display_id"))
        groups.setdefault(key, []).append(control)
    matches = []
    for items in groups.values():
        observed = set().union(*(labels(control) for control in items))
        title = any("asks for your consent to use your personal data" in value for value in observed)
        if title and {"consent", "do not consent", "manage options"} <= observed:
            matches.append(items)
    return matches


def ump_consent_controls(window):
    groups = ump_consent_groups(window)
    return groups[0] if len(groups) == 1 else ()


def is_ump_consent(window):
    return bool(ump_consent_groups(window))


def ump_decline_control(window):
    items = ump_consent_controls(window)
    context = [control for control in items if labels(control) & {"consent", "do not consent", "manage options"}
               or any("asks for your consent to use your personal data" in value for value in labels(control))]
    if not context or any(type(control.get("window_id")) is not int or control["window_id"] < 0
                          or type(control.get("display_id")) is not int or control["display_id"] < 0
                          or control.get("window_active") is not True or control.get("window_focused") is not True
                          for control in context):
        return None
    return choose_unique([(1, control) for control in items
                          if control.get("enabled") is True and labels(control) == {"do not consent"}
                          and (control.get("clickable") is True
                               or control.get("class_name", "").rsplit(".", 1)[-1] == "Button")])


def is_terms(window):
    if is_ump_consent(window):
        return True
    strong = {"data collection disclosure", "شفافیت جمع آوری داده"}
    if text_contains(window, strong):
        return True
    # Permanent privacy/terms footer links are not a modal consent dialog.
    consent = {"agree and continue", "i agree", "accept terms", "موافقم و ادامه می دهم", "می پذیرم"}
    return text_contains(window, TERMS_WORDS) and text_contains(window, consent)


def is_notification(window):
    return (window.get("package") in NOTIFICATION_PACKAGES
            and text_contains(window, {"notification", "notifications", "اعلان", "نوتیفیکیشن"}))


def is_notification_shade(window):
    return (window.get("package") == "com.android.systemui"
            and window.get("component") in {"NotificationShade", "com.android.systemui/NotificationShade"})


def is_ad_activity(window):
    component = str(window.get("component", ""))
    activity = component.partition("/")[2] or component
    words = close_tokens(activity.rsplit(".", 1)[-1])
    if any(close_tokens(hint) <= words for hint in AD_ACTIVITY_HINTS):
        return True
    # Fullscreen/video alone is also used by ordinary media apps. Require a
    # configured ad namespace before treating those broader names as an ad.
    sdk = activity.casefold().startswith(AD_ACTIVITY_NAMESPACE_PREFIXES)
    return sdk and "activity" in words and (
        bool(words & {"fullscreen", "video", "ad", "reward", "rewarded"}) or {"full", "screen"} <= words)


def is_ad(window):
    if is_ump_consent(window):
        return False
    return (is_ad_activity(window)
            or text_contains(window, {"advertisement", "sponsored", "test ad", "تبلیغ"}))


def is_loading(window, package):
    if is_ump_consent(window):
        return False
    return (window.get("package") == package
            and text_contains(window, {normalized(word) for word in LOADING_DIALOG_WORDS if normalized(word)}))


def is_blocking_ad(window, package):
    """An inline banner is not an obstruction to a visible Connect control."""
    if not is_ad(window):
        return False
    if is_ad_activity(window) or window.get("package") != package:
        return True
    selected = explicit_control(window, CONNECT_SELECTORS)
    if selected is None:
        selected = choose_unique([(1, control) for control in controls(window)
                                  if control.get("package", package) == package
                                  and labels(control) & CONNECT_WORDS])
    if selected is None:
        if (not isinstance(CONNECT_POSITION, (tuple, list)) or len(CONNECT_POSITION) != 2
                or any(type(value) is not int for value in CONNECT_POSITION)):
            return True
        point = CONNECT_POSITION
        selected_bounds = None
    else:
        point = center(bounds(selected))
        selected_bounds = bounds(selected)
    for control in controls(window):
        left, top, right, bottom = bounds(control)
        covers_connect = left <= point[0] < right and top <= point[1] < bottom
        if not covers_connect or bounds(control) == selected_bounds:
            continue
        words = labels(control)
        ad_label = any(needle in word for needle in {"advertisement", "sponsored", "test ad", "تبلیغ"}
                       for word in words)
        foreign = control.get("package") not in (None, "", package)
        if ad_label or "WebView" in control.get("class_name", "") or foreign:
            return True
    return False


class Cycle:
    def __init__(self, device, package):
        self.device, self.package = device, package
        self.user = device.settings().get("android_user")
        self.user = "current" if self.user is None else str(self.user)
        self.last_action = float("-inf")
        self.connect_at = float("-inf")
        self.vpn_route_observed = False
        self.last_observation_error = None
        self.latest_observation_window = None
        self.last_snapshot_record = None
        self.consumed_navigation_tokens = set()
        self.pending_read_recovery = False
        self.post_dwell_resume = None
        self.return_pending = False
        self.recent_ad_focus = None
        self.last_read_stats = None
        self.missing_close_reason = "not_observed"
        self.missing_close_grace_seconds = 0.0
        self.last_navigation_result = None
        self.last_navigation_reported_reason = None
        self.last_permission_error = None
        self.vpn_setup = False
        self.resume_after_license = False
        self.vpn_wait_reasons = set()
        self.vpn_consent_focus = None
        self.vpn_pending = False
        self.last_crash_error = None
        self.last_crash_probe_error = None
        self.last_crash_fallback = float("-inf")
        self.target_crash = None
        self.home_component = None
        self.home_checked = False
        self.invalidate_idle_monitor()
        self.ad_close_attempts = {}
        self.ad_unsafe_targets = set()
        self.last_ad_close = None
        self.ad_skip_pending = False
        self.ad_landing_returns = 0
        self.ad_landing_origin = None
        self.missing_ad_close = None
        self.missing_ad_close_backs = {}
        self.last_ad_window = None
        self.ad_diagnostic = {}
        self.post_connect_dwell_active = False
        self.post_connect_dwell_complete = False
        self.observed_post_connect_ad = None
        self.ad_progress_wait = None
        self.ad_progress_blocked = False
        self.last_ad_controls_digest = None
        self.last_ad_controls_at = float("-inf")

    def log(self, message):
        self.device.log(message)

    def await_license_result(self, options, initial=None):
        """Only Play can resolve licensing. Observe the app's return without interacting."""
        try:
            return self.wait_for_play_return(options, initial)
        except (AttemptExpired, OSError, RuntimeError) as error:
            # A timeout here must never turn into a cold start or data clear.
            raise PlayLicenseRequired() from error

    def wait_for_play_return(self, options, initial):
        deadline = time.monotonic() + PLAY_LICENSE_WAIT_SECONDS
        if not self.package or (initial and initial.get("package") != self.package):
            raise PlayLicenseRequired()
        origin = self.vpn_return_focus(initial) if initial else None
        previous = None
        delay = POLL_SECONDS
        self.log("Google Play license screen detected. Waiting for the assigned app without input")
        while time.monotonic() < deadline:
            time.sleep(min(delay, max(0, deadline - time.monotonic())))
            if time.monotonic() >= deadline:
                break
            delay = min(8, delay * 2)
            try:
                view = self.device.inspect_window(**options)
            except (RuntimeError, OSError):
                previous = None
                continue
            focus = self.vpn_return_focus(view) if view else None
            if not focus or view["focus_observation"]["elapsed_seconds"] > VPN_SNAPSHOT_MAX_SECONDS:
                previous = None
                continue
            if origin is not None and focus != origin:
                break
            origin = focus
            if view.get("package") == "com.android.vending" or is_play_license(view):
                previous = None
                continue
            if view.get("package") != self.package:
                break
            activity = self.canonical_component(view["component"]).partition("/")[2]
            if activity not in ("com.xdvpn.app.MainActivity", self.package + ".MainActivity"):
                previous = None
                continue
            current = (focus, view["focus_observation"]["token"], activity)
            if previous == current:
                if self.device.app_package() != self.package or not self.current_vpn_user(focus[0]):
                    break
                foreground = self.device.adb(CRASH_FOCUS_COMMAND)
                focused = re.findall(r"(?m)^[ \t]*mCurrentFocus=Window\{([a-fA-F0-9]+) u(\d+) ([^ }\n]+)\}", foreground)
                if (len(focused) != 1 or focused[0][0] != current[1] or focused[0][1] != str(focus[0])
                        or self.canonical_component(focused[0][2]) != self.canonical_component(view["component"])
                        or license_in_focus(foreground) or time.monotonic() >= deadline):
                    break
                self.log("Assigned main activity returned after Play check. Resuming without relaunch")
                return view
            previous = current
            delay = POLL_SECONDS
        raise PlayLicenseRequired()

    def observe(self, *, verification_only=False):
        started = time.monotonic()
        self.latest_observation_window = None
        # A previous snapshot's fallback verdict cannot describe this read.
        self.pending_read_recovery = False
        self.missing_close_reason = "not_evaluated"
        self.missing_close_grace_seconds = 0.0
        try:
            options = {"windows": True} if UI_ALL_WINDOWS else {}
            if UI_INSPECTION_PRIORITY is not None:
                options["priority"] = UI_INSPECTION_PRIORITY
            if verification_only:
                # The broker closes and verifies the old reader first. Never use
                # this one-shot stock dump for input or navigation.
                options["reader"] = "legacy"
            window = self.device.inspect_window(**options)
            if is_play_license(window):
                if verification_only:
                    raise PlayLicenseRequired()
                window = self.await_license_result(options, window)
            if verification_only:
                proof = self.paired_focus(window)
                if (not proof or proof.get("hierarchy_state") != "available" or window.get("truncated")
                        or self.user not in ("current", str(proof["user"]))):
                    return None
                return window
            finished = time.monotonic()
            self.last_read_stats = {"rpc_seconds": max(0.0, finished - started),
                                    "stable_focus": window.get("stable") is True,
                                    "application_hierarchy_missing": application_hierarchy_missing(window)}
            self.last_observation_error = None
            if window.get("stable"):
                self.latest_observation_window = window
                self.last_snapshot_record = window, finished, dict(self.last_read_stats)
                if self.ad_skip_pending:
                    self.ad_skip_pending = False
                    self.log("Fresh screen after Skip; checking for a Close/Dismiss/X control")
                return window
            return None
        except (RuntimeError, OSError) as error:
            self.last_read_stats = {"rpc_seconds": max(0.0, time.monotonic() - started),
                                    "stable_focus": False, "error_class": type(error).__name__}
            detail = str(error)
            if detail != self.last_observation_error:
                self.log("Waiting for readable Android UI: " + detail)
                self.last_observation_error = detail
            return None

    def paired_focus(self, window):
        proof = window.get("focus_observation")
        if (window.get("stable") is not True or not isinstance(proof, dict)
                or proof.get("schema") != "xenoid.wm-focus-observation/v1"
                or proof.get("exact_match") is not True or proof.get("geometry_match") is not True
                or type(proof.get("display_id")) is not int or proof["display_id"] != window.get("display_id")
                or proof.get("package") != window.get("package")
                or not isinstance(proof.get("component"), str) or not isinstance(window.get("component"), str)
                or self.canonical_component(proof.get("component", "")) != self.canonical_component(window.get("component", ""))
                or not isinstance(proof.get("token"), str) or not re.fullmatch(r"[0-9a-fA-F]{1,32}", proof["token"])
                or type(proof.get("user")) is not int or proof["user"] < 0):
            return None
        elapsed = proof.get("elapsed_seconds")
        if type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed < 0:
            return None
        return proof

    def navigation_read_failed(self, token, reason):
        # The broker consumed this observation before any input. The next
        # iteration must prove focus, progress, controls and routing again.
        self.consumed_navigation_tokens.add(token)
        self.latest_observation_window = None
        self.missing_close_reason = reason
        self.pending_read_recovery = True
        report = self.ad_diagnostic
        report["pre_input_failures"] = report.get("pre_input_failures", 0) + 1
        report["last_pre_input_failure"] = reason
        self.log("Back verification expired before input; waiting for a fresh observation")
        return False

    def navigation_poll(self, window, deadline, reserve):
        """Draw from one finite reserve on failed pre-input proof, never renew an offer."""
        if not self.pending_read_recovery:
            return deadline, reserve, self.ad_observation_delay(window)
        self.pending_read_recovery = False
        # Break lockstep across emulators and leave the provider idle after
        # cleanup. No additional actions are allowed on this observation.
        delay = random.uniform(3.0, 9.0)
        if deadline is not None and reserve > 0 and window and is_ad_activity(window) and window.get("package") == self.package:
            # Compensate for slow re-acquisition. The broker still enforces
            # its original five-second lease on every individual operation.
            duration = (self.last_read_stats or {}).get("rpc_seconds", 0)
            credit = min(reserve, duration + AD_NAV_SNAPSHOT_MAX_SECONDS + delay)
            deadline += credit
            reserve -= credit
            report = self.ad_diagnostic
            report["reserve_seconds"] = round(report.get("reserve_seconds", 0) + credit, 2)
        return deadline, reserve, delay

    def tap_observed_navigation(self, window, reason):
        """Choose a fresh one-shot native action; never fall back to coordinates or an ADB key."""
        proof = self.paired_focus(window)
        record = self.last_snapshot_record
        now = time.monotonic()
        if proof is None:
            self.missing_close_reason = "focus_or_geometry_unproven"
            return False
        if self.user not in ("current", str(proof["user"])):
            self.missing_close_reason = "unexpected_android_user"
            return False
        if (record is None or self.latest_observation_window is not window or record[0] is not window or
                not 0 <= now - record[1] <= AD_NAV_SNAPSHOT_MAX_SECONDS or self.last_action > record[1]):
            self.missing_close_reason = "snapshot_not_latest_or_expired"
            return False
        if self.observed_navigation_back(window) is None:
            self.missing_close_reason = "native_back_not_observed"
            return False
        token = window.get("native_navigation_observation")
        handler = getattr(self.device, "click_window_action", None)
        if not isinstance(token, str) or not token.startswith("xenoid-native-navigation/v1:") or not callable(handler):
            self.missing_close_reason = "native_navigation_offer_unavailable"
            return False
        if token in self.consumed_navigation_tokens:
            self.missing_close_reason = "navigation_read_expired"
            return False
        try:
            result = handler({"observation": token}, "back")
        except RuntimeError as error:
            # Only these broker reads (node proof and display routing) time
            # out before the tap. Never retry an unknown acknowledgement.
            if str(error) not in {"Navigation reader verification failed: ui_reader_timeout",
                                  "Display configuration timed out",
                                  "Display configuration transport timed out"}:
                raise
            self.last_navigation_result = None
            return self.navigation_read_failed(token, "navigation_read_expired")
        if not isinstance(result, dict) or result.get("official_backend") != "xenoid_native":
            raise RuntimeError("Official native navigation was not confirmed")
        self.last_navigation_result = {key: result.get(key) for key in
            ("handled", "action", "reason", "official_backend", "input_sent", "verification_seconds", "observation_age_seconds", "verification_stages")}
        if result.get("reason") != self.last_navigation_reported_reason:
            self.log("Native navigation verification " + json.dumps(self.last_navigation_result, separators=(",", ":")))
            self.last_navigation_reported_reason = result.get("reason")
        self.consumed_navigation_tokens.add(token)
        if result.get("handled") is not True:
            if result.get("handled") is not False or result.get("input_sent") is not False or result.get("action") != "back":
                raise RuntimeError("Unknown native navigation acknowledgement")
            code = result.get("reason", "native_navigation_not_sent")
            if code in ("navigation_reader_epoch_unreadable", "navigation_observation_stale"):
                return self.navigation_read_failed(token, code)
            self.missing_close_reason = code if isinstance(code, str) and re.fullmatch(r"[a-z_]{1,96}", code) else "native_navigation_not_sent"
            return False
        if result.get("input_sent") is not True or result.get("action") != "back":
            raise RuntimeError("Official native navigation input was not confirmed")
        self.invalidate_idle_monitor()
        self.last_action = time.monotonic()
        self.ad_progress_wait = None
        self.ad_progress_blocked = False
        self.missing_close_reason = "observed_native_navigation_sent"
        self.ad_diagnostic["back_acknowledged"] = True
        self.last_ad_window = None  # The pre-input snapshot is not clearance evidence.
        self.log("Input sent: " + reason)
        return True


    def tap(self, control, reason):
        return self.tap_point(*center(bounds(control)), reason)

    def tap_point(self, x, y, reason):
        self.invalidate_idle_monitor()
        if TAP_BACKEND != "native":
            raise ValueError("TAP_BACKEND must be 'native'; this scenario requires official Xenoid native input")
        self.device.tap(x, y)
        self.last_action = time.monotonic()
        self.log("Input sent: " + reason)
        return True


    def check_target_crash(self):
        if self.target_crash:
            raise RuntimeError("The assigned app crashed during this QA attempt: " + self.target_crash)

    def close_crash_dialog(self, window):
        if not is_crash_dialog(window):
            return False
        component = normalized(window.get("component", ""))
        target_pattern = r"application (?:error|not responding):\s*" + re.escape(self.package.casefold()) + r"(?:$|\s)"
        if self.package and re.search(target_pattern, component):
            self.target_crash = window.get("component", self.package)
            self.log("Assigned app crash detected: " + self.target_crash)
        if not DISMISS_ANDROID_CRASH_DIALOGS:
            return False
        if time.monotonic() - self.last_action < ACTION_COOLDOWN_SECONDS:
            return False
        selected = choose_unique([(120, control) for control in controls(window)
                                  if control.get("resource_id", "") in CRASH_CLOSE_IDS])
        if selected is None:
            selected = choose_unique([(100, control) for control in controls(window)
                                      if labels(control) & CRASH_CLOSE_WORDS])
        if selected is None:
            return False
        try:
            result = self.tap(selected, "close Android crash dialog (Bluetooth or app keeps stopping)")
        except (RuntimeError, OSError) as error:
            if str(error) != self.last_crash_error:
                self.log("Waiting to close Android crash dialog: " + str(error))
                self.last_crash_error = str(error)
            return False
        self.last_crash_error = None
        return result

    def service_crash_once(self):
        # A normal dwell does not need an expensive UIAutomator process. Probe
        # just the focused window, and dump controls only for an error overlay.
        try:
            focus = self.device.adb(CRASH_FOCUS_COMMAND)
        except (RuntimeError, OSError) as error:
            if str(error) != self.last_crash_probe_error:
                self.log("Waiting for crash-window probe: " + str(error))
                self.last_crash_probe_error = str(error)
            return False
        self.last_crash_probe_error = None
        if license_in_focus(focus):
            # Also protect an already-visible license screen at entry and cleanup.
            raise PlayLicenseRequired()
        text = normalized(focus)
        hinted = any(marker in text for marker in CRASH_FOCUS_HINTS)
        ordinary = bool(re.search(r"mCurrentFocus=Window\{[^}]*\bu\d+\s+[^ /]+/[^}]+\}", str(focus)))
        empty = not text or "mcurrentfocus=null" in text
        fallback = (not hinted and not ordinary and not empty
                    and time.monotonic() - self.last_crash_fallback >= CRASH_FALLBACK_SECONDS)
        if not hinted and not fallback:
            return False
        if fallback:
            self.last_crash_fallback = time.monotonic()
        window = self.observe()
        return bool(window and self.close_crash_dialog(window))

    def close_control(self, window, selectors=(), *, geometric=False, geometry_window=None):
        selected = explicit_control(window, selectors)
        if selected:
            return selected
        scored = []
        ad = is_ad(window) and not is_terms(window)
        for control in controls(window):
            words = labels(control)
            tail = control.get("resource_id", "").rsplit("/", 1)[-1].casefold()
            actionable = control.get("clickable") or control.get("class_name", "").rsplit(".", 1)[-1] in {"Button", "ImageButton"}
            zero_timer = ad and actionable and any(re.fullmatch(
                r"(?:close|skip|dismiss)(?: ad)?\s*(?:in|after)?\s*\(?0\)?\s*(?:s|sec|seconds?)?", word)
                for word in words)
            if zero_timer:
                cleared = dict(control)
                for field in ("text", "content_desc"):
                    if re.fullmatch(r"(?:close|skip|dismiss)(?: ad)?\s*(?:in|after)?\s*\(?0\)?\s*(?:s|sec|seconds?)?",
                                    normalized(control.get(field, ""))):
                        cleared[field] = "Close"
                zero_timer = not close_rejected(cleared, ad=ad)
            if close_rejected(control, ad=ad) and not zero_timer:
                continue
            if zero_timer:
                scored.append((100, control))
                continue
            if (tail in CLOSE_IDS or ad and actionable and tail in AD_PACKED_CLOSE_IDS
                    or ad and close_tokens(control.get("resource_id", "").rsplit("/", 1)[-1]) & {"close", "dismiss", "skip"}):
                scored.append((110, control))
            elif words & CLOSE_WORDS or ad and actionable and semantic_close_label(control):
                scored.append((100, control))
            elif actionable and words & CLOSE_SYMBOLS:
                scored.append((90, control))
        if scored or not geometric or not ad:
            return choose_ad_close(scored, window) if ad else choose_unique(scored)
        # An ambiguous semantic match stays ambiguous. Geometry uses only actual
        # observed clickable controls, with no CTA/countdown or descriptive copy.
        all_boxes = [bounds(control) for control in controls(geometry_window or window)]
        width = max((box[2] for box in all_boxes), default=0)
        height = max((box[3] for box in all_boxes), default=0)
        for control in controls(window):
            left, top, right, bottom = bounds(control)
            w, h = right - left, bottom - top
            if (control.get("class_name", "").rsplit(".", 1)[-1] in {"Button", "ImageButton", "ImageView", "View"}
                    and control.get("clickable") and not close_rejected(control, ad=True)
                    and labels(control) <= GEOMETRIC_CLOSE_LABELS
                    and top <= height * .18 and (right <= width * .22 or left >= width * .78)
                    and 0 < w <= width * .18 and 0 < h <= height * .18 and .65 <= w / h <= 1.6):
                scored.append((20, control))
        return choose_unique(scored)

    @staticmethod
    def ad_target_key(window, control):
        return (window.get("package"), window.get("component"),
                control.get("resource_id", ""), normalized(control.get("text", "")),
                normalized(control.get("content_desc", "")), bounds(control))

    def ad_attempt_key(self, window, control):
        # A later creative/dialog with the same Close ID gets its own budget.
        # An unchanged hierarchy cannot consume the entire loop in repeated taps.
        visible_state = tuple((item.get("resource_id", ""), item.get("class_name", ""),
                               normalized(item.get("text", "")), normalized(item.get("content_desc", "")),
                               bounds(item), bool(item.get("clickable")))
                              for item in controls(window))
        return self.ad_target_key(window, control), visible_state

    def ad_control_choices(self, window, *, emit_log=True):
        enumerate_controls = getattr(self.device, "clickable_controls", None)
        if enumerate_controls is not None:
            choices = enumerate_controls(window)
        else:
            # Existing saved SDKs remain compatible with the new editable file.
            choices = [{**item, "index": index} for index, item in enumerate(
                (item for item in window.get("controls", ()) if item.get("clickable") is True), 1)]
        # Keep non-clickable labels for diagnostics. A label alone cannot
        # authorize a tap on itself or an inferred parent.
        for item in window.get("controls", ()):
            if item.get("clickable") is not True and self.close_control(
                    {**window, "controls": [{**item, "enabled": True}]}, AD_CLOSE_SELECTORS) is not None:
                choices.append({**item, "index": len(choices) + 1, "selection_basis": "semantic_label"})
        material = json.dumps([{key: item.get(key) for key in (
            "index", "text", "content_desc", "resource_id", "class_name", "package", "bounds",
            "enabled", "clickable", "selection_basis")} for item in choices],
            sort_keys=True, separators=(",", ":"), default=str)
        digest = hashlib.sha256(material.encode()).hexdigest()
        if (emit_log and AD_LIST_CLICKABLE_CONTROLS and is_ad(window) and digest != self.last_ad_controls_digest
                and time.monotonic() - self.last_ad_controls_at >= AD_CONTROL_LOG_INTERVAL_SECONDS):
            self.last_ad_controls_digest = digest
            self.last_ad_controls_at = time.monotonic()
            self.log("Observed ad controls: " + str(len(choices)))
            for choice in choices:
                payload = json.dumps(choice, sort_keys=True, ensure_ascii=False)
                if len(payload) <= 1400:
                    self.log("Ad control " + payload)
                else:
                    parts = [payload[index:index + 1400] for index in range(0, len(payload), 1400)]
                    for index, part in enumerate(parts, 1):
                        self.log(f"Ad control {choice['index']} part {index}/{len(parts)}: " + part)
        return choices

    def ad_close_control(self, window, *, emit_log=True):
        if (is_play_license(window) or window.get("stable") is not True or window.get("package") != self.package
                or window.get("truncated") or application_hierarchy_missing(window)):
            return None
        choices = self.ad_control_choices(window, emit_log=emit_log)
        # System navigation is listed for inspection, but belongs to the
        # separately verified last-resort Back path, never Close detection.
        candidates = [item for item in choices if item.get("window_type") != "TYPE_SYSTEM"]
        selected = self.close_control({**window, "controls": candidates}, AD_CLOSE_SELECTORS)
        if (unsafe_dismissal(window, selected) or selected.get("clickable") is not True
                or AD_CLOSE_SELECTORS and self.close_control({**window, "controls": [selected]}) is None):
            return None
        # Enumeration indexes belong to the list, not the legacy control value.
        # Preserve the original snapshot node for existing scripts/diagnostics.
        selected = next((item for item in window.get("controls", ())
                         if all(selected.get(key) == value for key, value in item.items())),
                        {key: value for key, value in selected.items() if key not in {"index", "selection_basis"}})
        key = self.ad_target_key(window, selected)
        attempt = self.ad_attempt_key(window, selected)
        limit = (AD_SKIP_SAME_STATE_ATTEMPT_LIMIT if ad_action_kind(selected) == "skip"
                 else AD_SAME_TARGET_ATTEMPT_LIMIT)
        if (attempt in self.ad_unsafe_targets
                or limit > 0 and self.ad_close_attempts.get(attempt, 0) >= limit):
            return None
        return selected

    def ad_progress(self, window):
        """Read visible timer/progress evidence, including nonclickable text."""
        if not is_ad(window):
            return None
        items = window.get("controls", ())
        height = max((box[3] for item in items if (box := bounds(item))), default=0)
        signals = []
        for item in items:
            box = bounds(item)
            labels_here = labels(item)
            progress_bar = item.get("class_name", "").rsplit(".", 1)[-1] == "ProgressBar"
            for label in labels_here:
                number = re.fullmatch(r"\(?\s*(\d+)\s*(?:s|sec|seconds?|ثانیه)?\s*\)?", label)
                timer_words = bool(close_tokens(label) & {"second", "seconds", "sec", "remaining", "left", "ثانیه"})
                action_words = bool(close_tokens(label) & {"close", "skip", "wait", "dismiss", "بستن", "انتظار", "رد"})
                contextual = re.search(r"\d+", label) if timer_words or action_words and (" in " in label or " after " in label) else None
                if (number and box and height and box[1] <= height * AD_COUNTDOWN_TOP_FRACTION
                        or contextual):
                    value = int((number or contextual)[1] if number else contextual[0])
                    if value > 0:
                        signals.append(("countdown", item.get("resource_id", ""), value))
            if progress_bar:
                percent = next((re.search(r"(\d+(?:\.\d+)?)\s*%", label) for label in labels_here
                                if re.search(r"(\d+(?:\.\d+)?)\s*%", label)), None)
                if percent is not None:
                    value = float(percent[1])
                    if value < 100:
                        signals.append(("progress", item.get("resource_id", ""), value))
                else:
                    signals.append(("unknown", item.get("resource_id", ""), item.get("content_desc", "")))
            if item.get("enabled") is False and self.close_control(
                    {**window, "controls": [{**item, "enabled": True}]}, AD_CLOSE_SELECTORS) is not None:
                signals.append(("unknown", "disabled_close", item.get("resource_id", "")))
        return tuple(signals) if signals else None

    def wait_for_ad_progress(self, window, *, unusable=False):
        # A real enabled Close wins even if a decorative progress view remains.
        if not unusable and self.close_control(window, AD_CLOSE_SELECTORS, geometric=False) is not None:
            self.ad_progress_wait = None
            return False
        signals = self.ad_progress(window)
        if not signals:
            self.ad_progress_wait = None
            return False
        for value in (AD_PROGRESS_WAIT_SECONDS, AD_PROGRESS_STALL_SECONDS):
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError("Ad progress budgets must be finite nonnegative seconds")
        now = time.monotonic()
        key = (window.get("package"), self.canonical_component(window.get("component", "")))
        state = self.ad_progress_wait
        if state is None or state["key"] != key:
            state = {"key": key, "started": now, "changed": now, "signals": signals, "exhausted": False}
            self.ad_progress_wait = state
            self.log("Waiting for observed ad countdown/progress before last-resort Back")
        elif state["signals"] != signals:
            state.update(signals=signals, changed=now, exhausted=False)
        unknown = all(signal[0] == "unknown" for signal in signals)
        expired = (unknown and AD_PROGRESS_WAIT_SECONDS and now - state["started"] >= AD_PROGRESS_WAIT_SECONDS)
        stalled = AD_PROGRESS_STALL_SECONDS and now - state["changed"] >= AD_PROGRESS_STALL_SECONDS
        if expired or stalled:
            if not state["exhausted"]:
                state["exhausted"] = True
                self.log("Ad progress unresolved after configured " + ("wait budget" if expired else "stall budget")
                         + "; allowing only the verified last-resort Back path")
            return False
        self.ad_progress_blocked = True
        return True

    def close_ad_control(self, window, selected):
        if not selected or self.ad_close_control(window, emit_log=False) != selected:
            return False
        if self.vpn_setup:
            # A dialog can obscure the underlying activity name in the UI tree.
            # Recheck WindowManager before sending a startup Close.
            try:
                focus = self.device.adb(CRASH_FOCUS_COMMAND)
            except (RuntimeError, OSError):
                return False
            if license_in_focus(focus):
                raise PlayLicenseRequired()
        record = self.last_snapshot_record
        if record is not None and (self.latest_observation_window is not window
                                   or not 0 <= time.monotonic() - record[1] <= AD_NAV_SNAPSHOT_MAX_SECONDS):
            return False
        key = self.ad_target_key(window, selected)
        kind = ad_action_kind(selected)
        self.tap(selected, "skip advertisement/video" if kind == "skip" else "close advertisement/popup")
        if kind == "skip":
            self.ad_skip_pending = True
            self.log("Skip is intermediate; waiting for a fresh screen and any remaining Close control")
        self.ad_progress_wait = None
        self.ad_progress_blocked = False
        attempt = self.ad_attempt_key(window, selected)
        self.ad_close_attempts[attempt] = self.ad_close_attempts.get(attempt, 0) + 1
        if is_ad(window):
            self.last_ad_close = {"target": attempt, "at": time.monotonic(),
                                  "component": window.get("component", ""),
                                  "package": window.get("package", ""), "action": kind}
        return True

    def nested_close_label(self, window):
        """A single Close container can expose the same caption as a second node.

        This shape permits waiting for a verified system Back only. Neither
        the caption nor an inferred clickable ancestor is a tap target.
        """
        candidates = [c for c in controls(window)
                      if self.close_control({**window, "controls": [c]}, AD_CLOSE_SELECTORS)]
        if len(candidates) != 2:
            return False
        outer, inner = sorted(candidates, key=lambda c: c.get("clickable") is not True)
        if (outer.get("class_name") != "android.view.View" or outer.get("clickable") is not True
                or inner.get("class_name") != "android.widget.TextView" or inner.get("clickable") is not False
                or normalized(outer.get("content_desc")) != "close" or normalized(inner.get("text")) != "close"
                or outer.get("window_id") != inner.get("window_id")):
            return False
        for node in candidates:
            if (node.get("window_active") is not True or node.get("window_focused") is not True
                    or node.get("window_type") != "TYPE_APPLICATION" or node.get("package") != self.package
                    or type(node.get("window_id")) is not int or type(node.get("display_id")) is not int
                    or node["display_id"] != window.get("display_id") or labels(node) != {"close"}
                    or close_rejected(node, ad=True) or conflicting_ad_label(node)):
                return False
        l, t, r, b = bounds(outer)
        left, top, right, bottom = bounds(inner)
        return l < left < right < r and t < top < bottom < b

    def covered_interstitial_close(self, window):
        """Recognize an obscured button or a Close label without an action.

        Never tap either layer. Only the normal, separately verified Android
        navigation path may handle this case after the same progress and grace checks.
        """
        proof = self.paired_focus(window)
        if (window.get("package") != self.package or window.get("truncated")
                or not is_ad_activity(window) or not proof or proof.get("hierarchy_state") != "available"
                or proof.get("active_application_windows") != 1
                or self.user not in ("current", str(proof["user"]))):
            return False
        button = self.close_control(window)
        if not button:
            return self.nested_close_label(window)
        native = [c for c in controls(window) if c.get("class_name") == "android.widget.ImageButton"
                  and normalized(c.get("content_desc")) == "interstitial close button"]
        label_only = False
        if native:
            if len(native) != 1 or button != native[0]:
                return False
        else:
            if sum(self.close_control({**window, "controls": [c]}) is not None for c in controls(window)) != 1:
                return False
            label_only = (button.get("class_name") == "android.widget.TextView"
                          and button.get("clickable") is False and labels(button) == {"close"})
            if not label_only and (button.get("class_name") != "android.widget.Button"
                                   or labels(button) not in ({"close"}, {"skip"})):
                return False
        if (button.get("window_active") is not True
                or button.get("window_focused") is not True or button.get("window_type") != "TYPE_APPLICATION"
                or type(button.get("window_id")) is not int or button.get("package") != self.package
                or button.get("display_id") != window.get("display_id") or conflicting_ad_label(button)
                or close_rejected(button, ad=True)):
            return False
        if label_only:
            return True
        if button.get("clickable") is not True:
            return False
        # A redirect or two acknowledged Close taps can leave the very same
        # control in place. Do not tap it again or reset its action budget.
        attempt = self.ad_attempt_key(window, button)
        if (attempt in self.ad_unsafe_targets or
                (ad_action_kind(button) == "close" and AD_SAME_TARGET_ATTEMPT_LIMIT > 0
                 and self.ad_close_attempts.get(attempt, 0) >= AD_SAME_TARGET_ATTEMPT_LIMIT)):
            return True
        x, y = center(bounds(button))
        for item in controls(window):
            l, t, r, b = bounds(item)
            # A WebView description may cover the button without itself
            # being actionable. The veto in unsafe_dismissal still applies.
            if (l <= x < r and t <= y < b
                    and all(item.get(k) == button[k] for k in ("window_id", "display_id", "package"))
                    and (item.get("clickable") is True or
                         (item.get("clickable") is False and item.get("window_type") == "TYPE_APPLICATION"
                          and item.get("window_active") is True and item.get("window_focused") is True
                          and unsafe_dismissal({**window, "controls": [button, item]}, button)))
                    and conflicting_ad_label(item)):
                return True
        return False

    def service_missing_ad_close(self, window):
        """Use one observed native Back when a confirmed ad exposes no Close.

        Main screens and permission/terms dialogs never enter this path. Numeric
        progress and accessibility window IDs do not create a new ad identity.
        A Back attempt is not readiness: callers still verify the resulting UI.
        """
        if (window.get("stable") is not True or window.get("package") != self.package or not is_ad_activity(window)
                or is_terms(window) or is_notification(window) or is_crash_dialog(window)
                or window.get("package") == VPN_PACKAGE):
            self.missing_ad_close = None
            self.missing_close_reason = "not_a_confirmed_ad"
            return False
        covered = self.covered_interstitial_close(window)
        if self.wait_for_ad_progress(window, unusable=covered):
            self.missing_ad_close = None
            self.missing_close_reason = "ad_countdown_or_progress_wait"
            return False
        # An ambiguous pair of real Close controls is not an absent Close.
        if not covered and any(self.close_control({**window, "controls": [control]}, AD_CLOSE_SELECTORS,
                                               geometric=False) is not None for control in controls(window)):
            self.missing_ad_close = None
            self.missing_close_reason = "semantic_close_present_or_ambiguous"
            return False
        def semantic_text(value):
            return re.sub(r"\d+(?:\.\d+)?", "#", normalized(value))
        content = tuple(sorted({(control.get("class_name", ""), control.get("resource_id", ""),
                                 semantic_text(control.get("text", "")), semantic_text(control.get("content_desc", "")),
                                 bool(control.get("clickable"))) for control in controls(window)}))
        proof = self.paired_focus(window)
        identity = ((proof["token"], proof["user"], proof["display_id"]) if proof is not None else None)
        key = (window.get("package"), self.canonical_component(window.get("component", "")), identity, content)
        now = time.monotonic()
        if self.missing_ad_close is None or self.missing_ad_close[0] != key:
            # Only the broker's matched independent WM samples may credit a
            # slow inspection. Time before RPC dispatch/setup cannot count.
            credited = (min(AD_MISSING_CLOSE_BACK_SECONDS, proof["elapsed_seconds"])
                        if proof is not None and proof.get("basis") == "independent_wm_focus_pair" else 0.0)
            if self.ad_progress_blocked:
                credited = 0.0
                self.ad_progress_blocked = False
            self.missing_ad_close = key, now - credited
        self.missing_close_grace_seconds = max(0.0, now - self.missing_ad_close[1])
        if (now - self.missing_ad_close[1] < AD_MISSING_CLOSE_BACK_SECONDS
                or now - self.last_action < ACTION_COOLDOWN_SECONDS
                or self.missing_ad_close_backs.get(key, 0) >= AD_MISSING_CLOSE_BACK_LIMIT):
            self.missing_close_reason = ("grace_not_elapsed" if self.missing_close_grace_seconds < AD_MISSING_CLOSE_BACK_SECONDS
                else "action_cooldown" if now - self.last_action < ACTION_COOLDOWN_SECONDS else "back_attempt_budget_exhausted")
            return False
        reason = ("leave ad with unusable dismissal control via observed Android Back" if covered
                  else "leave confirmed ad with partial app hierarchy via observed Android Back"
                  if application_hierarchy_missing(window) else "dismiss ad with no exposed Close via observed Android Back")
        if not self.tap_observed_navigation(window, reason):
            return False
        self.missing_ad_close_backs[key] = self.missing_ad_close_backs.get(key, 0) + 1
        self.missing_ad_close = None
        return True

    def return_from_ad_landing(self, window):
        """Use a freshly observed SystemUI Back control after an ad redirect.

        Sending Back is not proof that the ad closed. Both callers still require
        fresh unobstructed app observations afterwards. No key-injection fallback.
        """
        now = time.monotonic()
        origin = self.ad_landing_origin
        if origin is not None:
            same_ad = (window.get("stable") is True and is_ad_activity(window)
                       and window.get("package") == origin["package"]
                       and self.canonical_component(window.get("component", "")) == origin["component"])
            if now - origin["at"] > AD_LANDING_PROVENANCE_SECONDS:
                self.ad_landing_origin = None
            elif same_ad:
                if (origin.get("observed_redirect") or origin.get("action") == "skip") and self.ad_close_control(window) is not None:
                    return False  # A newly returned ad exposes its real Close control.
                if self.wait_for_ad_progress(window):
                    return False
                # Store Back can reveal the same ad instead of the app. Only
                # that proven origin receives one separately bounded Back.
                # An unchanged ad after this tap still fails normal readiness.
                if (origin["attempts"] >= AD_LANDING_ORIGIN_BACK_LIMIT
                        or now - self.last_action < ACTION_COOLDOWN_SECONDS):
                    return False
                if not self.tap_observed_navigation(window,
                        "dismiss originating ad after store return via observed Android Back"):
                    return False
                origin["attempts"] += 1
                return True
            elif window.get("package") == self.package and not is_ad(window):
                self.ad_landing_origin = None
        previous = self.last_ad_close
        automatic = self.observed_post_connect_ad
        # Some creatives open their configured store without any close tap.
        # Only the real owned AdActivity observed during this cycle's completed
        # post-permission dwell may explain that landing. Its original read time
        # is retained; the finite allowance covers the dwell plus recovery.
        automatic_age_limit = max(START_WAIT_SECONDS) + CONNECTED_WAIT_SECONDS + AD_LANDING_PROVENANCE_SECONDS
        from_dwell = (self.post_connect_dwell_complete and automatic is not None
                      and 0 <= now - automatic["at"] <= automatic_age_limit
                      and (previous is None or previous["at"] < automatic["at"]))
        if from_dwell:
            previous = automatic
        known_origin = (previous is not None and
                        (from_dwell or now - previous["at"] <= AD_LANDING_PROVENANCE_SECONDS))
        configured_return = (self.post_connect_dwell_complete and
                             not AD_LANDING_REQUIRE_OBSERVED_AD and not known_origin)
        if (window.get("package") not in AD_LANDING_PACKAGES
                or not known_origin and not configured_return):
            return False
        if known_origin and not from_dwell:
            self.ad_unsafe_targets.add(previous["target"])
        if self.ad_landing_returns >= AD_LANDING_RETURN_LIMIT:
            raise RuntimeError("Configured ad landing return limit exhausted; assigned app is not ready")
        if now - self.last_action < ACTION_COOLDOWN_SECONDS:
            return False
        if not self.tap_observed_navigation(window, "return from ad landing via observed Android Back"):
            return False
        self.ad_landing_returns += 1
        if configured_return:
            # The panel explicitly names this destination. Do not manufacture
            # an unseen AdActivity or authorize a second same-origin Back.
            self.ad_landing_origin = None
            self.log("Returned from configured ad destination after completed dwell: " + window["package"])
            return True
        self.log(("Observed post-Connect ad reached configured external package: " if from_dwell
                  else "Ad Skip reached configured external package: " if previous.get("action") == "skip"
                  else "Ad close reached configured external package: ") + window["package"]
                 + "; using observed Android Back without reset")
        self.ad_landing_origin = {"package": previous["package"],
                                  "component": self.canonical_component(previous["component"]),
                                  "at": time.monotonic(), "attempts": 0,
                                  "observed_redirect": from_dwell, "action": previous.get("action")}
        return True

    def observe_post_connect_ad(self, window):
        if (self.post_connect_dwell_active and window.get("package") == self.package
                and is_ad_activity(window) and self.paired_focus(window) is not None
                and not is_terms(window) and not is_notification(window) and not is_crash_dialog(window)):
            self.observed_post_connect_ad = {"package": self.package,
                "component": self.canonical_component(window.get("component", "")),
                "at": time.monotonic()}

    @staticmethod
    def observed_navigation_back(window):
        if window.get("stable") is not True or type(window.get("display_id")) is not int:
            return None
        matches = []
        for control in window.get("navigation_controls", ()):
            box = bounds(control)
            viewport = control.get("window_bounds")
            if (control.get("resource_id") != "com.android.systemui:id/back"
                    or control.get("package") != "com.android.systemui"
                    or control.get("enabled") is not True or control.get("clickable") is not True
                    or control.get("window_type") != "TYPE_SYSTEM"
                    or control.get("window_title") != "Navigation bar"
                    or type(control.get("window_id")) is not int or type(control.get("window_layer")) is not int
                    or control.get("display_id") != window.get("display_id")
                    or box is None or not isinstance(viewport, (list, tuple)) or len(viewport) != 4
                    or any(type(value) is not int for value in viewport)
                    or not (viewport[0] <= box[0] < box[2] <= viewport[2]
                            and viewport[1] <= box[1] < box[3] <= viewport[3])):
                continue
            matches.append((1, control))
        return choose_unique(matches)

    def ad_failure_evidence(self, window):
        """Record bounded metadata from the held ad snapshot, never another read.

        No screenshot, URLs, free-form ad copy or editable field contents enter
        the event log. Label hashes and recognized policy words distinguish
        anonymous, rejected, ambiguous and exhausted close observations.
        """
        if not is_ad_activity(window) or is_terms(window) or is_notification(window) or is_crash_dialog(window):
            return
        items = list(window.get("controls", ()))
        encoded = json.dumps(window, sort_keys=True, separators=(",", ":"), default=str).encode()
        selected = self.close_control(window, AD_CLOSE_SELECTORS, geometric=False)
        available = self.ad_close_control(window, emit_log=False)
        candidates = sum(self.close_control({**window, "controls": [item]}, AD_CLOSE_SELECTORS,
                                            geometric=False) is not None for item in controls(window))
        if application_hierarchy_missing(window) or window.get("truncated"):
            reason = "application_hierarchy_unavailable"
        elif available is not None:
            reason = "close_still_observed"
        elif not candidates:
            # A CTA can veto an explicit dismissal ID or accessibility label
            # before it enters the candidate list. Never log the label itself.
            hint = any(labels(item) & (CLOSE_WORDS | CLOSE_SYMBOLS) or semantic_close_label(item)
                       or item.get("resource_id", "").rsplit("/", 1)[-1].casefold() in CLOSE_IDS | AD_PACKED_CLOSE_IDS
                       for item in items)
            reason = "semantic_close_rejected" if hint else "no_semantic_close"
        elif selected is None:
            reason = "ambiguous_semantic_close"
        else:
            # An obscured, non-clickable or vetoed label can have zero attempts.
            attempt = self.ad_attempt_key(window, selected)
            limit = (AD_SKIP_SAME_STATE_ATTEMPT_LIMIT if ad_action_kind(selected) == "skip"
                     else AD_SAME_TARGET_ATTEMPT_LIMIT)
            exhausted = limit > 0 and self.ad_close_attempts.get(attempt, 0) >= limit
            reason = "close_attempt_budget_exhausted" if exhausted else "semantic_close_rejected"
        vocabulary = CLOSE_LABEL_TOKENS | CLOSE_REJECT_TOKENS | AD_CLOSE_INFO_TOKENS
        rows, used = [], 0
        # Actionable/control-ID nodes precede anonymous layout containers when
        # the output budget is insufficient for every observed node.
        ordered = sorted(enumerate(items), key=lambda pair: (
            not bool(pair[1].get("clickable")), not bool(pair[1].get("resource_id")), pair[0]))
        for index, item in ordered[:128]:
            rid = str(item.get("resource_id", ""))
            safe_id = rid if (not rid or re.fullmatch(
                r"(?:[A-Za-z_][A-Za-z0-9_.]*:id/)?[A-Za-z_][A-Za-z0-9_.$-]{0,100}", rid)) else "sha256:" + hashlib.sha256(rid.encode()).hexdigest()
            label_values = [str(item.get(field, "")) for field in ("text", "content_desc")]
            tokens = set().union(*(close_tokens(value) for value in label_values))
            cls = str(item.get("class_name", ""))
            row = {"index": index, "id": safe_id, "class": cls if re.fullmatch(r"[A-Za-z0-9_.$]{0,120}", cls) else "unrecognized",
                   "bounds": bounds(item), "enabled": item.get("enabled") is True,
                   "clickable": item.get("clickable") is True,
                   "window": item.get("window_id"), "display": item.get("display_id"),
                   "label_sha256": hashlib.sha256(json.dumps(label_values, ensure_ascii=False).encode()).hexdigest(),
                   "policy_words": sorted(tokens & vocabulary)[:24], "other_word_count": len(tokens - vocabulary),
                   "positive_countdown": any(int(n) > 0 for value in label_values for n in re.findall(r"\d+", value)),
                   "rejected": close_rejected(item, ad=True)}
            line = "Ad control evidence " + json.dumps(row, separators=(",", ":"))
            if len(line.encode()) > 1600 or used + len(line.encode()) + 1 > 24576:
                continue
            rows.append(line)
            used += len(line.encode()) + 1
        proof = self.paired_focus(window)
        back = self.observed_navigation_back(window)
        record = self.last_snapshot_record
        held_age = (max(0.0, time.monotonic() - record[1]) if record is not None and record[0] is window else None)
        snapshot_sha = hashlib.sha256(encoded).hexdigest()
        window_rows, window_used = [], 0
        for index, item in enumerate(window.get("windows", ())[:16]):
            row = {key: item.get(key) for key in
                   ("window_id", "window_layer", "window_type", "window_bounds", "window_active", "window_focused",
                    "display_id", "root_node_present_in_XML", "root_package", "raw_node_count")}
            row.update(snapshot_sha256=snapshot_sha, index=index, control_count=len(item.get("controls", ())))
            line = "Ad window evidence " + json.dumps(row, separators=(",", ":"))
            if len(line.encode()) > 1600 or window_used + len(line.encode()) + 1 > 8192:
                continue
            window_rows.append(line)
            window_used += len(line.encode()) + 1
        observation = "Ad observation evidence " + json.dumps({
            "schema": "xenoid.ad-observation-evidence/v1", "snapshot_sha256": snapshot_sha,
            "held_snapshot_age_seconds": held_age, "last_read": self.last_read_stats,
            "fallback_reason": self.missing_close_reason, "grace_seconds": self.missing_close_grace_seconds,
            "focus_pair": ({key: proof.get(key) for key in
                ("exact_match", "basis", "elapsed_seconds", "hierarchy_read_seconds", "hierarchy_inspection_seconds",
                 "geometry_match", "geometry", "hierarchy_state", "application_windows", "active_application_windows",
                 "node_age_basis")} if proof is not None else None)}, separators=(",", ":"))
        navigation = "Ad navigation evidence " + json.dumps({
            "schema": "xenoid.ad-navigation-evidence/v1", "snapshot_sha256": snapshot_sha,
            "last_native_navigation": self.last_navigation_result,
            "native_back_bounds": back.get("bounds") if back else None,
            "native_back_window_bounds": back.get("window_bounds") if back else None}, separators=(",", ":"))
        observation_ok, navigation_ok = len(observation.encode()) <= 1600, len(navigation.encode()) <= 1600
        self.log("Ad close evidence " + json.dumps({"schema": "xenoid.ad-close-evidence/v1",
                 "snapshot_sha256": snapshot_sha, "reason": reason,
                 "controls_total": len(items), "controls_recorded": len(rows),
                 "controls_omitted": len(items) - len(rows), "semantic_candidates": candidates,
                 "observed_native_back": self.observed_navigation_back(window) is not None,
                 "back_attempts": sum(self.missing_ad_close_backs.values()),
                 "application_hierarchy_missing": application_hierarchy_missing(window),
                 "window_count": len(window.get("windows", ())), "windows_recorded": len(window_rows),
                 "windows_omitted": max(0, len(window.get("windows", ())) - len(window_rows)),
                 "observation_recorded": observation_ok, "navigation_recorded": navigation_ok,
                 "source": "held_snapshot_no_additional_read"}, separators=(",", ":")))
        if observation_ok:
            self.log(observation)
        if navigation_ok:
            self.log(navigation)
        for line in window_rows:
            self.log(line)
        for line in rows:
            self.log(line)
        return reason

    def ad_failure(self, message):
        window = self.last_ad_window or {}
        owner = str(window.get("package", "unknown"))
        component = str(window.get("component", "unknown"))
        # Diagnose the exact already-observed state that exhausted the budget.
        # Reading again here could hide a transient blocker or add UI work.
        visible = controls(window)
        control_reason = self.ad_failure_evidence(window)
        report = self.ad_diagnostic
        missing = application_hierarchy_missing(window)
        if report.get("phase") == "connect":
            reason = "connect_not_confirmed"
        elif report.get("verification") == "late_read":
            reason = "verification_read_late"
        elif not window:
            reason = ("reader_timeout" if (self.last_observation_error or "").endswith("ui_reader_timeout")
                      else "no_fresh_observation")
        elif missing or window.get("truncated"):
            reason = "application_hierarchy_unavailable"
        elif report.get("back_acknowledged") and is_blocking_ad(window, self.package):
            reason = "blocking_ad_observed_after_back"
        elif report.get("verification"):
            reason = "clearance_not_confirmed"
        elif report.get("late_read"):
            reason = "action_read_late"
        else:
            reason = control_reason or "foreground_not_ready"
        diagnostic = {**report, "reason": reason, "control_reason": control_reason,
                      "application_hierarchy_missing": missing,
                      "stable": window.get("stable") is True,
                      "loading": is_loading(window, self.package),
                      "terms": is_terms(window), "notification": is_notification(window),
                      "ad": is_ad(window), "blocking_ad": is_blocking_ad(window, self.package),
                      "control_count": len(window.get("controls", ())),
                      "enabled_control_count": len(visible),
                      "connect_label_matches": sum(control.get("package", self.package) == self.package
                                                    and bool(labels(control) & CONNECT_WORDS)
                                                    for control in visible),
                      "connect_selector_matches": sum(any(matches(control, selector) for selector in CONNECT_SELECTORS)
                                                       for control in visible),
                      "active_windows": [{key: item.get(key) for key in
                                          ("window_id", "window_layer", "window_type", "window_bounds",
                                           "window_active", "window_focused", "display_id")}
                                         for item in window.get("windows", ())
                                         if item.get("window_active") or item.get("window_focused")]}
        return RuntimeError(message + " | foreground=" + owner + " | component=" + component
                            + " | recorded_close_attempts=" + str(sum(self.ad_close_attempts.values()))
                            + " | predicates=" + json.dumps(diagnostic, separators=(",", ":")))

    def terms_close_control(self, window):
        selected = self.close_control(window, TERMS_CLOSE_SELECTORS)
        if selected:
            return selected
        titles = [control for control in window.get("controls", ())
                  if bounds(control) and any(word in value for value in labels(control)
                         for word in ("data collection disclosure", "شفافیت جمع آوری داده"))]
        if len(titles) != 1:
            return None
        title = titles[0]
        title_box = bounds(title)
        screen_width = max((bounds(control)[2] for control in controls(window)), default=0)
        rtl = any("شفافیت" in value for value in labels(title))
        candidates = []
        for control in controls(window):
            if labels(control) or ("Button" not in control.get("class_name", "")
                                   and not control.get("clickable")):
                continue
            left, top, right, bottom = bounds(control)
            width, height = right - left, bottom - top
            leading = left >= screen_width * .7 if rtl else right <= screen_width * .3
            title_height = title_box[3] - title_box[1]
            header = (bottom <= title_box[1]
                      or abs(center(bounds(control))[1] - center(title_box)[1]) <= max(height, title_height))
            if leading and header and 0 < width <= screen_width * .2 and .65 <= width / height <= 1.5:
                candidates.append((1, control))
        return choose_unique(candidates)

    def service_dialog(self, window, *, vpn=False, ads=False):
        if is_play_license(window):
            raise PlayLicenseRequired()
        if is_notification_shade(window):
            return self.close_notification_shade(window)
        # Crash overlays take priority in every phase, including waits and cleanup.
        if is_crash_dialog(window):
            return self.close_crash_dialog(window)
        if time.monotonic() - self.last_action < ACTION_COOLDOWN_SECONDS:
            return False
        if ads and self.return_from_ad_landing(window):
            return True
        package = window.get("package")
        if package == VPN_PACKAGE:
            # Only the launch and connection loops may answer a verified request.
            if vpn:
                raise RuntimeError("Android VPN consent required outside connection setup")
            return False
        if is_notification(window):
            selected = choose_unique([(100, control) for control in controls(window)
                                      if control.get("resource_id", "").endswith(":id/permission_allow_button")])
            if selected is None:
                selected = choose_unique([(80, control) for control in controls(window)
                                          if labels(control) & {"allow", "اجازه دادن", "مجاز"}])
            if selected:
                return self.tap(selected, "allow notification permission")
            return False
        if is_ump_consent(window):
            if window.get("package") != self.package:
                return False
            selected = ump_decline_control(window)
            if selected:
                return self.tap(selected, "decline UMP personal-data consent")
            return False
        if is_terms(window):
            selected = self.terms_close_control(window)
            if selected:
                return self.tap(selected, "close terms/disclosure")
            return False
        if ads:
            selected = self.ad_close_control(window)
            if selected:
                return self.close_ad_control(window, selected)
            return self.service_missing_ad_close(window)
        return False


    def close_notification_shade(self, window):
        if (not is_notification_shade(window)
                or time.monotonic() - self.last_action < ACTION_COOLDOWN_SECONDS):
            return False
        return self.tap_observed_navigation(window, "close Android notification shade via observed Back")


    def wait(self, seconds, *, dialogs=False, vpn=False, ads=False, fail_on_target_crash=True,
             periodic_ui=True):
        if dialogs:
            values = (IDLE_FOCUS_POLL_SECONDS, IDLE_UI_MIN_SECONDS, IDLE_UI_MAX_SECONDS)
            if (any(type(value) not in (int, float) or not math.isfinite(value) or value <= 0
                    for value in values) or IDLE_UI_MAX_SECONDS < IDLE_UI_MIN_SECONDS):
                raise ValueError("Use positive finite idle polling intervals; maximum must cover minimum")
            self.invalidate_idle_monitor()
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            handled = False
            if dialogs:
                window = self.observe_idle() if periodic_ui else self.observe_idle(periodic_ui=False)
                if window:
                    if not ads:
                        self.observe_post_connect_ad(window)
                    handled = self.service_dialog(window, vpn=vpn, ads=ads)
                if handled:
                    self.invalidate_idle_monitor()
            else:
                self.service_crash_once()
            if fail_on_target_crash:
                self.check_target_crash()
            # After input, immediately read again rather than reusing the old
            # controls or waiting for the idle backoff. The action cooldown still
            # applies to that fresh window and prevents a repeated instant tap.
            if handled:
                continue
            remaining = deadline - time.monotonic()
            if remaining > 0:
                if dialogs:
                    if not periodic_ui and not self._idle_ui_failed:
                        cadence = IDLE_FOCUS_POLL_SECONDS
                    else:
                        until_ui = self._idle_ui_due - time.monotonic()
                        cadence = min(IDLE_FOCUS_POLL_SECONDS,
                                      until_ui if until_ui > 0 else IDLE_UI_MIN_SECONDS)
                else:
                    cadence = CRASH_POLL_SECONDS
                time.sleep(min(cadence, remaining))

    def invalidate_idle_monitor(self):
        self._idle_focus = None
        self._idle_ui_due = float("-inf")
        self._idle_ui_interval = None
        self._idle_action_seen = self.last_action
        self._idle_ui_failed = False

    def observe_idle(self, *, periodic_ui=True):
        """Return only a fresh full snapshot, or None when no read is due.

        No hierarchy or coordinates are cached. Focus changes and crash hints
        bypass the backoff. Passive dwell can disable periodic full reads;
        its next workflow stage always obtains a new hierarchy.
        """
        now = time.monotonic()
        try:
            focus = self.device.adb(CRASH_FOCUS_COMMAND)
            self.last_crash_probe_error = None
        except (RuntimeError, OSError) as error:
            if str(error) != self.last_crash_probe_error:
                self.log("Waiting for idle-window probe: " + str(error))
                self.last_crash_probe_error = str(error)
            focus = ""
        signature = normalized(focus)
        ordinary = bool(re.search(r"mCurrentFocus=Window\{[^}]*\bu\d+\s+[^ /]+/[^}]+\}", str(focus)))
        hinted = any(marker in signature for marker in CRASH_FOCUS_HINTS)
        changed = signature != self._idle_focus or self.last_action != self._idle_action_seen
        if not (changed or hinted or not ordinary
                or (periodic_ui or self._idle_ui_failed) and now >= self._idle_ui_due):
            return None
        self._idle_focus = signature
        self._idle_action_seen = self.last_action
        window = self.observe()
        self._idle_ui_failed = window is None
        finished = time.monotonic()
        if window is None or changed or hinted or not ordinary:
            interval = IDLE_UI_MIN_SECONDS
        else:
            interval = min(IDLE_UI_MAX_SECONDS,
                           (self._idle_ui_interval or IDLE_UI_MIN_SECONDS) * 2)
        self._idle_ui_interval = interval
        self._idle_ui_due = finished + interval
        return window

    def ad_observation_delay(self, window):
        """Sleep between active-stage reads; re-read promptly after an input."""
        if (not window or not is_ad(window)
                or time.monotonic() - self.last_action < POLL_SECONDS):
            return POLL_SECONDS
        if self.ad_close_control(window, emit_log=False) is not None:
            return POLL_SECONDS
        signals = self.ad_progress(window) or ()
        countdowns = [signal[2] for signal in signals if signal[0] == "countdown"]
        if countdowns:
            return min(AD_COUNTDOWN_RECHECK_SECONDS, max(POLL_SECONDS, min(countdowns)))
        return AD_STATE_POLL_SECONDS

    def check_dwell_return(self, window, deadline):
        """Recover a verified HOME or a recent test ad's external browser once.

        No input on external apps. Never treat a relaunch, a permission alone,
        or the absence of the original window as a successful dismissal.
        """
        if not self.post_connect_dwell_complete or not window:
            return False
        package = window.get("package")
        if (package == VPN_PACKAGE or is_crash_dialog(window) or is_notification(window)
                or is_terms(window) or is_notification_shade(window)):
            return False
        now = time.monotonic()
        focus = self.vpn_return_focus(window)
        if package == self.package:
            if focus and is_ad_activity(window):
                self.recent_ad_focus = focus, now
            if not self.return_pending:
                return False
            if focus == self.post_dwell_resume and not is_loading(window, self.package):
                if (self.current_vpn_user(focus[0]) and self.returned_vpn_route() and self.vpn_allowed()
                        and (deadline is None or time.monotonic() < deadline)):
                    self.return_pending = False
                    self.log("Assigned app, VPN route and grant confirmed after task return")
                    # Always read again. This window predates the route probe.
            return True
        if not focus or self.post_dwell_resume is not None or is_ad(window) or package in AD_LANDING_PACKAGES:
            return False
        browser = (package == "org.chromium.webview_shell" and self.canonical_component(window["component"])
                   == "org.chromium.webview_shell/org.chromium.webview_shell.WebViewBrowserActivity")
        if browser:
            if (not self.recent_ad_focus or self.recent_ad_focus[0] != focus or
                    not 0 <= now - self.recent_ad_focus[1] <= AD_LANDING_PROVENANCE_SECONDS):
                return False
        elif not self.is_home_window(window):
            return False
        if (not self.current_vpn_user(focus[0]) or time.monotonic() - now > AD_NAV_SNAPSHOT_MAX_SECONDS
                or deadline is not None and time.monotonic() >= deadline):
            return False
        self.post_dwell_resume = focus
        self.return_pending = True
        if browser and self.last_ad_close:
            self.ad_unsafe_targets.add(self.last_ad_close["target"])
        self.device.app_open()
        self.invalidate_idle_monitor()
        self.missing_ad_close = None
        self.latest_observation_window = None
        self.log("Resumed assigned app after post-dwell " + ("browser redirect" if browser else "HOME"))
        return True

    def ad_screen_clear(self, window):
        return (not self.return_pending and not self.ad_skip_pending and window and window.get("stable") is True
                and window.get("package") == self.package
                and not is_loading(window, self.package)
                and not application_hierarchy_missing(window)
                and not is_blocking_ad(window, self.package)
                and not is_crash_dialog(window) and not is_terms(window) and not is_notification(window))

    def slow_verification_budget(self):
        # One additional read may take as long as the preceding slow read.
        latency = (self.last_read_stats or {}).get("rpc_seconds", 0)
        verify = min(AD_SLOW_READ_VERIFY_MAX_SECONDS, latency + 2 * POLL_SECONDS)
        return verify if verify > AD_FINAL_READY_VERIFY_SECONDS else None

    def confirm_ad_clearance(self, quiet_since, *, verification_seconds=None):
        """Confirm a late clear app without granting another action/recovery budget."""
        single_read = verification_seconds is not None
        if verification_seconds is None:
            verification_seconds = AD_FINAL_READY_VERIFY_SECONDS
        if not verification_seconds:
            return False
        deadline = time.monotonic() + verification_seconds
        while time.monotonic() < deadline:
            time.sleep(min(POLL_SECONDS, max(0, deadline - time.monotonic())))
            window = self.observe()
            self.last_ad_window = window
            if time.monotonic() > deadline:
                self.ad_diagnostic["verification"] = "late_read"
                return False
            if window is None:
                self.ad_diagnostic["verification"] = "unavailable"
                if single_read:
                    return False
                continue
            if not self.ad_screen_clear(window):
                self.ad_diagnostic["verification"] = "blocked"
                return False
            if time.monotonic() - quiet_since >= POST_ACTION_QUIET_SECONDS:
                self.log("Fresh app window confirmed clear after the observation deadline")
                return window
            self.ad_diagnostic["verification"] = "quiet_period_incomplete"
        return False

    def dismiss_ads(self):
        self.ad_diagnostic = {"phase": "dismiss_ads"}
        self.last_navigation_result = None
        if any(type(value) not in (int, float) or not math.isfinite(value) or value < 0
               for value in (AD_RECOVERY_VERIFY_SECONDS, AD_FINAL_READY_VERIFY_SECONDS, AD_SLOW_READ_VERIFY_MAX_SECONDS,
                             AD_READ_RESERVE_SECONDS)):
            raise ValueError("Use a nonnegative finite post-Back verification allowance")
        deadline = time.monotonic() + AD_READY_SECONDS if AD_READY_SECONDS else None
        reserve = min(AD_READ_RESERVE_SECONDS, AD_READY_SECONDS or 0)
        recovery_verification_used = False
        quiet_since = None
        while deadline is None or time.monotonic() < deadline:
            window = self.observe()
            self.last_ad_window = window
            # A slow inspection can consume the whole action budget. Never
            # dispatch an input from that result, even if a Close is visible.
            if deadline is not None and time.monotonic() >= deadline:
                self.ad_diagnostic["late_read"] = True
                quiet_since = time.monotonic() if self.ad_screen_clear(window) else None
                break
            if self.check_dwell_return(window, deadline):
                quiet_since = None
                time.sleep(POLL_SECONDS)
                continue
            if window:
                if is_notification_shade(window):
                    self.close_notification_shade(window)
                    quiet_since = None
                    time.sleep(POLL_SECONDS)
                    continue
                if self.return_from_ad_landing(window):
                    quiet_since = None
                    time.sleep(POLL_SECONDS)
                    continue
            if window and is_crash_dialog(window):
                self.close_crash_dialog(window)
                self.check_target_crash()
                quiet_since = None
                time.sleep(POLL_SECONDS)
                continue
            if window and (is_terms(window) or is_notification(window) or window.get("package") == VPN_PACKAGE):
                return  # The caller handles blocking dialogs before the foreground hold.
            loading = window and is_loading(window, self.package)
            selected = self.ad_close_control(window) if window and not loading else None
            if selected and time.monotonic() - self.last_action >= ACTION_COOLDOWN_SECONDS:
                self.close_ad_control(window, selected)
                quiet_since = None
            elif window and self.service_missing_ad_close(window):
                quiet_since = None
                if deadline is not None and not recovery_verification_used:
                    deadline = max(deadline, time.monotonic() + AD_RECOVERY_VERIFY_SECONDS)
                    recovery_verification_used = True
            elif self.ad_screen_clear(window):
                if quiet_since is None:
                    quiet_since = time.monotonic()
                if time.monotonic() - quiet_since >= POST_ACTION_QUIET_SECONDS:
                    return
            else:
                quiet_since = None
            deadline, reserve, delay = self.navigation_poll(window, deadline, reserve)
            time.sleep(min(delay, max(0, deadline - time.monotonic())) if deadline is not None else delay)
        if quiet_since is not None and AD_FINAL_READY_VERIFY_SECONDS:
            # Allow for another equally slow UI read, with a hard cap. No
            # additional action or Back budget is granted during verification.
            allowance = self.slow_verification_budget()
            if self.confirm_ad_clearance(quiet_since, verification_seconds=allowance):
                return
        raise self.ad_failure("App readiness timed out after checking for a usable close control")


    def is_home_window(self, window):
        if window.get("package") == self.package:
            return False
        if not self.home_checked:
            output = self.device.adb(["shell", "cmd", "package", "resolve-activity", "--brief",
                                      "--user", self.user, "-a", "android.intent.action.MAIN",
                                      "-c", "android.intent.category.HOME"])
            found = re.findall(r"(?m)^([A-Za-z_][A-Za-z0-9_.]*/[A-Za-z0-9_.$]+)\s*$", output)
            self.home_checked = True
            if len(found) == 1:
                self.home_component = self.canonical_component(found[0])
            else:
                self.log("Android HOME activity could not be resolved; no app was reopened")
        return bool(self.home_component and
                    self.canonical_component(window.get("component", "")) == self.home_component)

    @staticmethod
    def canonical_component(value):
        owner, separator, activity = value.partition("/")
        if not separator:
            return value
        return owner + "/" + (owner + activity if activity.startswith(".") else activity)

    def prepare_screen(self, seconds, *, ads=True, blocking_ads_only=False):
        self.ad_diagnostic = {"phase": "prepare_screen"}
        self.last_navigation_result = None
        deadline = time.monotonic() + seconds if seconds else None
        quiet_since = None
        reserve = min(AD_READ_RESERVE_SECONDS, seconds or 0) if ads and self.post_connect_dwell_complete else 0
        reopened_from_home = False
        missing_since = None
        while deadline is None or time.monotonic() < deadline:
            window = self.observe()
            self.last_ad_window = window
            if deadline is not None and time.monotonic() >= deadline:
                self.ad_diagnostic["late_read"] = True
                quiet_since = time.monotonic() if self.ad_screen_clear(window) else None
                break
            if self.vpn_setup and window and window.get("package") == VPN_PACKAGE:
                self.respond_to_vpn(window, deadline)
                quiet_since = None
                time.sleep(min(POLL_SECONDS, max(0, deadline - time.monotonic())) if deadline is not None else POLL_SECONDS)
                continue
            if self.check_dwell_return(window, deadline):
                quiet_since = None
                time.sleep(POLL_SECONDS)
                continue
            if (not window and blocking_ads_only and not reopened_from_home
                    and (self.last_observation_error or "").endswith("stock_dump_no_xml")):
                if missing_since is None:
                    missing_since = time.monotonic()
                elif time.monotonic() - missing_since >= 15:
                    # An orphaned notification task may have no focus or XML.
                    # Never click or dismiss it. Ask Android to resume the pinned
                    # app once, only while the matching user has no focused window.
                    focus = self.device.adb(CRASH_FOCUS_COMMAND)
                    owners = re.findall(r"mFocusedApp=ActivityRecord\{[^}]*?\bu([0-9]+)\s+([^ /}]+)/", focus)
                    if (re.findall(r"mCurrentFocus=(\S+)", focus) == ["null"] and len(owners) == 1
                            and self.user in ("current", owners[0][0]) and owners[0][1] in NOTIFICATION_PACKAGES
                            and (deadline is None or time.monotonic() < deadline)):
                        reopened_from_home = True
                        self.device.app_open()
                        self.invalidate_idle_monitor()
                        self.log("Resumed assigned app after an unfocused permission task")
                        time.sleep(POLL_SECONDS)
                        continue
            else:
                missing_since = None
            if window:
                if ads and self.return_from_ad_landing(window):
                    quiet_since = None
                    time.sleep(POLL_SECONDS)
                    continue
            # A stale Android permission task can outlive the force-stopped app.
            # Closing it may reveal HOME instead of returning to the target app.
            # Recover only that resolved HOME activity, never an arbitrary app.
            foreign = window and window.get("package") != self.package
            known_overlay = window and (is_crash_dialog(window) or is_terms(window)
                                         or is_notification(window) or is_notification_shade(window) or is_ad_activity(window)
                                         or window.get("package") == VPN_PACKAGE)
            if foreign and not known_overlay and not self.post_connect_dwell_complete and self.is_home_window(window):
                quiet_since = None
                if not reopened_from_home:
                    reopened_from_home = True
                    self.device.app_open()
                    self.log("Reopened assigned app after Android HOME became foreground: " + self.package)
                time.sleep(POLL_SECONDS)
                continue
            loading = window and is_loading(window, self.package)
            ad_actions = ads and (not blocking_ads_only or not window
                                   or is_blocking_ad(window, self.package)
                                   or self.connect_control(window) is None)
            handled = (window and ((loading and ad_actions and self.service_missing_ad_close(window))
                       or (not loading and self.service_dialog(window, ads=ad_actions))))
            self.check_target_crash()
            blocked = (self.return_pending or not window or loading or is_crash_dialog(window) or is_terms(window) or is_notification(window)
                       or is_notification_shade(window)
                       or application_hierarchy_missing(window)
                       or window.get("package") == VPN_PACKAGE or (ads and is_blocking_ad(window, self.package)))
            if handled or blocked:
                quiet_since = None
            elif window.get("package") == self.package:
                # Some apps request consent during startup, before Connect is available.
                if self.vpn_setup and self.vpn_consent_focus is not None and not (
                        self.vpn_return_focus(window) == self.vpn_consent_focus
                        and self.current_vpn_user(self.vpn_consent_focus[0]) and self.vpn_allowed()):
                    quiet_since = None
                    time.sleep(min(POLL_SECONDS, max(0, deadline - time.monotonic())) if deadline is not None else POLL_SECONDS)
                    continue
                if quiet_since is None:
                    quiet_since = time.monotonic()
                if time.monotonic() - quiet_since >= POST_ACTION_QUIET_SECONDS:
                    return window
            else:
                quiet_since = None
            deadline, reserve, delay = self.navigation_poll(window, deadline, reserve)
            time.sleep(min(delay, max(0, deadline - time.monotonic())) if deadline is not None else delay)
        if quiet_since is not None and AD_FINAL_READY_VERIFY_SECONDS:
            confirmed = self.confirm_ad_clearance(quiet_since, verification_seconds=self.slow_verification_budget())
            if confirmed:
                return confirmed
        raise self.ad_failure("App did not return to an unobstructed foreground window")


    def connect_control(self, window):
        if application_hierarchy_missing(window):
            return None
        selected = explicit_control(window, CONNECT_SELECTORS)
        if selected is None:
            selected = choose_unique([(1, control) for control in controls(window)
                                      if control.get("package", self.package) == self.package
                                      and labels(control) & CONNECT_WORDS])
        return selected

    def connect(self, window=None):
        deadline = time.monotonic() + CONNECT_READY_SECONDS if CONNECT_READY_SECONDS else None
        while True:
            if window is None:
                remaining = deadline - time.monotonic() if deadline is not None else 0
                if deadline is not None and remaining <= 0:
                    break
                window = self.prepare_screen(remaining, blocking_ads_only=True)
                if deadline is not None and time.monotonic() >= deadline:
                    break
            selected = self.connect_control(window)
            if selected:
                self.tap(selected, "Connect button")
                self.connect_at = self.last_action
                return
            if CONNECT_POSITION is not None and not application_hierarchy_missing(window):
                point = CONNECT_POSITION
                if (not isinstance(point, (tuple, list)) or len(point) != 2
                        or any(type(value) is not int for value in point)):
                    raise ValueError("CONNECT_POSITION must be an explicit pair of integer coordinates")
                self.tap_point(*point, "configured Connect position " + str(point))
                self.connect_at = self.last_action
                return
            remaining = deadline - time.monotonic() if deadline is not None else None
            if remaining is not None and remaining <= 0:
                break
            time.sleep(min(POLL_SECONDS, remaining) if remaining is not None else POLL_SECONDS)
            window = None
        self.ad_diagnostic = {"phase": "connect"}
        raise self.ad_failure("No unique Connect control was found; set CONNECT_SELECTORS or CONNECT_POSITION")

    def vpn_prompt(self, window, *, phase="initial"):
        """Validate one self-contained Android snapshot and return its stable target."""
        def reject(reason):
            self.log_vpn_wait("no fresh, unobstructed system confirmation button on " + phase + " read: " + reason)
            return None

        if not window or window.get("package") != VPN_PACKAGE:
            return reject("no stable system VPN window")
        focus = self.vpn_return_focus(window)
        if not focus:
            return reject("focus, user or hierarchy not verified")
        if self.canonical_component(window["component"]) != VPN_CONFIRM:
            return reject("unexpected VPN activity")
        proof = window["focus_observation"]
        if proof["elapsed_seconds"] > VPN_SNAPSHOT_MAX_SECONDS:
            return reject("system UI snapshot too old")
        if proof.get("active_application_windows") != 1:
            return reject("active window count not verified")
        buttons = [c for c in window.get("controls", ()) if c.get("resource_id") == "android:id/button1"]
        if len(buttons) != 1:
            return reject("missing or ambiguous positive button")
        button = buttons[0]
        box = bounds(button)
        if (not box or button.get("package") != VPN_PACKAGE or button.get("class_name") != "android.widget.Button"
                or button.get("clickable") is not True or button.get("enabled") is not True
                or button.get("display_id") != focus[1] or button.get("window_type") != "TYPE_APPLICATION"
                or button.get("window_focused") is not True or button.get("window_active") is not True
                or type(button.get("window_id")) is not int or button["window_id"] < 0
                or type(button.get("window_layer")) is not int):
            return reject("positive button not actionable in the focused system window")
        # Accessibility IDs bind nodes to their owner within this one XML dump.
        # A later reader session may assign a different ID to the same WM window.
        owners = [w for w in window.get("windows", ()) if w.get("window_id") == button["window_id"]]
        if (len(owners) != 1 or owners[0].get("root_package") != VPN_PACKAGE
                or owners[0].get("root_node_present_in_XML") is not True
                or owners[0].get("window_active") is not True or owners[0].get("window_focused") is not True
                or owners[0].get("display_id") != focus[1] or owners[0].get("window_type") != "TYPE_APPLICATION"
                or owners[0].get("window_layer") != button["window_layer"]
                or owners[0].get("window_bounds") != button.get("window_bounds")):
            return reject("positive button has no unique matching Android window")
        x, y = center(box)
        area = bounds({"bounds": button.get("window_bounds")})
        if not area or not (area[0] <= x < area[2] and area[1] <= y < area[3]):
            return reject("positive button outside VPN window")
        warnings = [c for c in controls(window) if c.get("package") == VPN_PACKAGE
                    and c.get("resource_id") == VPN_PACKAGE + ":id/warning"]
        if (len(warnings) != 1 or warnings[0].get("window_id") != button["window_id"]
                or warnings[0].get("display_id") != focus[1]
                or warnings[0].get("window_layer") != button["window_layer"]):
            return reject("VPN warning and positive button do not share one window")
        for item in window.get("controls", ()):
            rect = bounds(item)
            if (item is not button and item.get("clickable") and rect
                    and rect[0] <= x < rect[2] and rect[1] <= y < rect[3]):
                return reject("another control covers the positive button")
        for other in window.get("windows", ()):
            rect = bounds({"bounds": other.get("window_bounds")})
            if type(other.get("window_layer")) is not int:
                return reject("unknown window layer")
            if (other["window_layer"] > button["window_layer"]
                    and (not rect or rect[0] <= x < rect[2] and rect[1] <= y < rect[3])):
                return reject("another window covers the positive button")
        # Both reads independently require ConfirmDialog, its warning and button1.
        # Only the OS focus, display geometry, dialog and button bounds cross reads.
        geometry = tuple(proof["geometry"]) if isinstance(proof.get("geometry"), (list, tuple)) else None
        return (focus, proof["token"], geometry, area, box), button

    def log_vpn_wait(self, reason):
        if reason not in self.vpn_wait_reasons:
            self.vpn_wait_reasons.add(reason)
            self.log("Waiting for Android VPN dialog: " + reason)

    def respond_to_vpn(self, window, deadline):
        """One native input at most, for the verified assignment during this launch only."""
        if not self.vpn_setup:
            raise RuntimeError("Android VPN consent required outside connection setup")
        self.vpn_pending = True
        if self.vpn_consent_focus is not None:
            return  # Wait for the first answer to settle. Never replay a tap.
        prompt = self.vpn_prompt(window)
        if not prompt:
            return
        if time.monotonic() - self.last_action < ACTION_COOLDOWN_SECONDS:
            return
        identity, first_button = prompt
        user, display = identity[0]
        if self.device.app_package() != self.package or not self.current_vpn_user(user):
            raise RuntimeError("VPN request does not match the assigned APK or Android user")
        listing = self.device.adb(["shell", "pm", "list", "packages", "-U", "--user", str(user), self.package])
        uids = re.findall(r"(?m)^package:" + re.escape(self.package) + r" uid:(\d+)[ \t]*$", listing)
        if len(uids) != 1 or int(uids[0]) // 100000 != user or not 10000 <= int(uids[0]) % 100000 <= 19999:
            raise RuntimeError("Could not verify the assigned VPN app UID")
        started = time.monotonic()
        activities = self.device.adb(["shell", "dumpsys", "activity", "-a", "activities"])
        if not vpn_request_matches(activities, self.package, uids[0], user, display):
            raise RuntimeError("Android VPN consent required; requester could not be verified")
        # A fresh UI read must still show the same focused window and single enabled button.
        fresh = self.vpn_prompt(self.observe(), phase="verification")
        now = time.monotonic()
        if not fresh:
            return
        if fresh[0] != identity:
            fields = ("user/display", "WindowManager token", "display geometry", "window bounds", "button bounds")
            changes = ", ".join(name for name, a, b in zip(fields, identity, fresh[0]) if a != b)
            self.log_vpn_wait("confirmation window or button changed during verification: " + changes)
            return
        if now - started > VPN_SNAPSHOT_MAX_SECONDS:
            self.log_vpn_wait("confirmation check exceeded the snapshot age limit")
            return
        if deadline is not None and now + POLL_SECONDS >= deadline:
            return
        self.vpn_consent_focus = (user, display)
        self.tap(fresh[1], "Android VPN confirmation for the assigned app")
        if first_button["window_id"] != fresh[1]["window_id"]:
            self.log("VPN confirmation used the fresh button after an accessibility window ID change")
        self.log("Waiting for Android to confirm the VPN grant")

    def vpn_allowed(self):
        try:
            output = self.device.adb(["shell", "appops", "get", "--user", self.user,
                                      self.package, "ACTIVATE_VPN"])
        except RuntimeError as error:
            detail = str(error)
            if detail != self.last_permission_error:
                self.log("Waiting for Android VPN permission state: " + detail)
                self.last_permission_error = detail
            return False
        self.last_permission_error = None
        modes = re.findall(r"^\s*ACTIVATE_VPN\s*:\s*([a-z_]+)(?=\s|;|$)", output, re.I | re.M)
        return len(modes) == 1 and modes[0].lower() == "allow"

    def vpn_return_focus(self, window):
        """Bind HOME and the resumed app to a complete, matching display and Android user."""
        proof = self.paired_focus(window)
        if (not proof or proof.get("hierarchy_state") != "available" or window.get("truncated")
                or type(proof.get("active_application_windows", 1)) is not int
                or proof.get("active_application_windows", 1) != 1
                or window["component"].partition("/")[0] != window.get("package")
                or self.user not in ("current", str(proof["user"]))):
            return None
        return proof["user"], proof["display_id"]

    def current_vpn_user(self, expected):
        if self.user != "current":
            return self.user == str(expected)
        return self.device.adb(["shell", "am", "get-current-user"]).strip() == str(expected)

    def sample_vpn_route(self):
        """True means connected, False means an explicit negative, None means unknown."""
        check = getattr(self.device, "check_v2_connection", None)
        if not callable(check):
            return None
        result = check()
        if not isinstance(result, dict) or result.get("retried") is not False:
            return None
        if result.get("connected") is True:
            self.vpn_route_observed = True
            return True
        if (result.get("connected") is False
                and result.get("detail") == "No connected Android VPN route found for " + self.package):
            return False
        return None

    def returned_vpn_route(self):
        return self.sample_vpn_route() is True

    def await_connected_ready(self):
        """Handle blockers while waiting for a fresh owned VPN route and clear UI.

        Permission is not connectivity. Unknown/negative route receipts never
        complete this stage. All work shares the original attempt deadline;
        neither a late popup nor a slow RPC grants another attempt budget.
        """
        deadline = getattr(self, "_attempt_deadline", time.monotonic() + ATTEMPT_TIMEOUT_SECONDS)
        quiet_since = None
        next_route = float("-inf")
        probes = 0
        permission_logged = False

        def guard():
            if time.monotonic() >= deadline:
                expire_attempt(None, None)

        def clear_focus(window):
            if not self.ad_screen_clear(window):
                return None
            return self.vpn_return_focus(window)

        guard()
        render = self.connect_at + CONNECT_RENDER_SECONDS - time.monotonic()
        if render > 0:
            time.sleep(min(render, max(0, deadline - time.monotonic())))
            guard()
        self.invalidate_idle_monitor()
        self.log("Adaptive connection wait: handling blockers; no fixed ad dwell")
        while True:
            guard()
            # A quiet-period boundary always needs a new full hierarchy. Idle
            # None means 'not due', never evidence that a screen is clear.
            forced = quiet_since is not None and time.monotonic() - quiet_since >= CONNECTED_QUIET_SECONDS
            if forced:
                window = self.observe()
            else:
                window = self.observe_idle()
            guard()
            if window is None:
                if forced or self._idle_ui_failed:
                    quiet_since = None
            else:
                self.last_ad_window = window
                if window.get("package") == VPN_PACKAGE:
                    quiet_since = None
                    self.vpn_pending = True
                    self.respond_to_vpn(window, deadline)
                    guard()
                    self.invalidate_idle_monitor()
                else:
                    guard()
                    focus = self.vpn_return_focus(window)
                    if window.get("package") == self.package and focus and is_ad_activity(window):
                        self.recent_ad_focus = focus, time.monotonic()
                        self.observed_post_connect_ad = {
                            "package": self.package,
                            "component": self.canonical_component(window.get("component", "")),
                            "at": time.monotonic(),
                        }
                    # Preserve the existing semantic Close/Skip and observed
                    # Back safeguards. A returning app may itself show an ad:
                    # handle that before waiting for its route to reappear.
                    handled = self.service_dialog(window, vpn=False, ads=True)
                    guard()
                    self.check_target_crash()
                    if handled:
                        quiet_since = None
                        self.invalidate_idle_monitor()
                        continue
                    if self.check_dwell_return(window, deadline):
                        guard()
                        quiet_since = None
                    else:
                        focus = clear_focus(window)
                        if not focus:
                            quiet_since = None
                        elif (time.monotonic() >= next_route or quiet_since is not None
                              and time.monotonic() - quiet_since >= CONNECTED_QUIET_SECONDS):
                            current_user = self.current_vpn_user(focus[0])
                            guard()
                            allowed = self.vpn_allowed() if current_user else False
                            guard()
                            if allowed:
                                self.vpn_pending = False
                                if not permission_logged:
                                    self.log("Android VPN permission confirmed during adaptive connection wait")
                                    permission_logged = True
                            connected = self.sample_vpn_route() if allowed else None
                            guard()
                            probes += 1
                            next_route = time.monotonic() + CONNECTED_ROUTE_POLL_SECONDS
                            # The route RPC can outlast the UI read or cause a
                            # new popup. Re-read before accepting its receipt;
                            # this snapshot is never reused for input here.
                            current = self.observe() if connected is True else None
                            guard()
                            self.check_target_crash()
                            if connected is True and clear_focus(current) == focus:
                                if quiet_since is None:
                                    quiet_since = time.monotonic()
                                elif time.monotonic() - quiet_since >= CONNECTED_QUIET_SECONDS:
                                    still_current = self.current_vpn_user(focus[0])
                                    guard()
                                    still_allowed = self.vpn_allowed() if still_current else False
                                    guard()
                                    # A slow final hierarchy read may outlive
                                    # the route it was meant to confirm. End
                                    # with a new owned-route receipt, never the
                                    # one from before that blocking UI read.
                                    confirmed = self.sample_vpn_route() if still_allowed else None
                                    guard()
                                    probes += 1
                                    if confirmed is not True:
                                        quiet_since = None
                                        continue
                                    self.log(f"Assigned VPN route verified before cleanup (adaptive probes={probes})")
                                    self.log(f"Adaptive readiness confirmed after {CONNECTED_QUIET_SECONDS:g}s clear foreground")
                                    return True
                            else:
                                quiet_since = None
                                if current is not None:
                                    self.invalidate_idle_monitor()
            self.check_target_crash()
            guard()
            pause = min(POLL_SECONDS, deadline - time.monotonic())
            if quiet_since is not None:
                pause = min(pause, max(0, quiet_since + CONNECTED_QUIET_SECONDS - time.monotonic()))
            if pause > 0:
                time.sleep(pause)

    def confirm_no_vpn(self):
        # The pinned SDK also returns a negative for an ambiguous UID or an
        # unreadable network list. Require independent, read-only evidence.
        user = self.user
        if user == "current":
            user = self.device.adb(["shell", "am", "get-current-user"]).strip()
        if not re.fullmatch(r"[0-9]{1,5}", user):
            return False
        packages = self.device.adb(["shell", "pm", "list", "packages", "-U", "--user", user, self.package])
        uids = re.findall(r"(?m)^package:" + re.escape(self.package) + r" uid:([0-9]+)$", packages)
        if len(uids) != 1 or int(uids[0]) // 100000 != int(user) or int(uids[0]) % 100000 < 10000:
            return False
        dump = self.device.adb(["shell", "dumpsys", "connectivity"])
        parts = re.split(r"(?m)^Current Networks:[ \t]*$", dump)
        if len(parts) != 2:
            return False
        section = re.split(r"(?m)^\S", parts[1], maxsplit=1)
        if len(section) != 2:
            return False
        # A VPN, even a different owner's, or a partial network record is
        # inconclusive. Keep the existing route recovery checks in that case.
        connected = False
        for line in section[0].splitlines():
            if "NetworkAgentInfo" not in line:
                continue
            transport = re.search(r"Transports:\s*([^]]*?)\s+Capabilities:", line)
            if (not line.lstrip().startswith("NetworkAgentInfo{network{") or not transport
                    or not transport[1].strip() or re.search(r"\bVPN\b", transport[1])
                    or not re.search(r"\bni\{[^}]+\}", line) or "ni{VPN" in line):
                return False
            if re.search(r"\bni\{[^}]*?\bCONNECTED\b", line):
                connected = True
        return connected

    def confirm_recovered_vpn_route(self):
        """Only a route already found in time earns this read-only confirmation."""
        deadline = time.monotonic() + VPN_ROUTE_VIEW_SECONDS
        current = self.observe()
        # Retry one empty reader result. A conflicting or unstable window is final.
        if current is None and (self.last_observation_error or "").rsplit(": ", 1)[-1] in {
                "ui_reader_timeout", "stock_dump_no_xml"}:
            remaining = deadline - time.monotonic()
            if remaining > 1:
                time.sleep(1)
                if time.monotonic() < deadline:
                    current = self.observe()
        if (time.monotonic() >= deadline or not self.ad_screen_clear(current)
                or not self.vpn_return_focus(current)):
            raise RuntimeError("Unable to confirm clear app after VPN route recovery")
        if not self.returned_vpn_route() or time.monotonic() >= deadline:
            raise VPNRouteUnavailable("Assigned VPN route no longer confirmed after VPN route recovery")

    def finish_vpn_check(self, seen):
        """Check the assigned UID's route before the intentional app shutdown."""
        deadline = time.monotonic() + VPN_ROUTE_GRACE_SECONDS
        probes = 0
        offline_candidate = seen is False and not self.vpn_route_observed
        while time.monotonic() < deadline:
            probes += 1
            connected = self.sample_vpn_route()
            if time.monotonic() >= deadline:
                break
            if connected:
                if probes > 1:
                    self.confirm_recovered_vpn_route()
                    probes += 1
                self.log(f"Assigned VPN route verified before cleanup (probes={probes})")
                return True
            offline_candidate = offline_candidate and connected is False
            if offline_candidate and probes == 2:
                # The dwell sample and two final probes all gave explicit
                # negatives. Do not spend the remaining grace on a known outage.
                if self.confirm_no_vpn() and time.monotonic() < deadline:
                    return False
            if probes == 1:
                self.log("Waiting for assigned VPN route before cleanup; no Connect replay")
            time.sleep(min(VPN_ROUTE_POLL_SECONDS, max(0, deadline - time.monotonic())))
        if seen or self.vpn_route_observed:
            raise VPNRouteUnavailable("Previously verified VPN route unavailable before cleanup")
        raise VPNRouteUnavailable("No verified VPN route during dwell or before cleanup")

    def vpn_status_labels(self, window):
        return {word for c in controls(window) if c.get("package", self.package) == self.package
                for word in labels(c)}

    def route_view(self, window, focus):
        return (window and window.get("package") == self.package and focus is not None
                and self.vpn_return_focus(window) == focus and not is_loading(window, self.package)
                and not is_blocking_ad(window, self.package) and not is_crash_dialog(window)
                and not is_terms(window) and not is_notification(window) and not is_notification_shade(window))

    def confirm_route_view(self, focus, deadline):
        """Refresh after a slow RPC. Never reuse this snapshot to authorize input."""
        if deadline is not None and time.monotonic() >= deadline:
            return False
        view = self.observe()
        if deadline is not None and time.monotonic() >= deadline:
            return False
        if view and view.get("package") == VPN_PACKAGE and not self.vpn_setup:
            raise RuntimeError("Android VPN consent required; no system input sent")
        return (self.route_view(view, focus)
                and not self.vpn_status_labels(view) & DISCONNECTED_WORDS)

    def approve_vpn(self, *, ads=True):
        deadline = time.monotonic() + VPN_READY_SECONDS if VPN_READY_SECONDS else None
        if not ads:
            # A full accessibility traversal competes with the first WebView
            # frame on a single-core guest. Charge only the time still owed
            # since the native input acknowledged Connect to this same deadline.
            until = self.connect_at + CONNECT_RENDER_SECONDS
            if deadline is not None:
                until = min(until, deadline)
            remaining = until - time.monotonic()
            if remaining > 0:
                time.sleep(remaining)
        last_loading = False
        loading_logged = False
        checked = fallback_used = verify_next = route_required = False
        resumed = None

        def recent():
            now = time.monotonic()
            return 0 <= now - observed_at <= AD_NAV_SNAPSHOT_MAX_SECONDS and (deadline is None or now < deadline)
        while deadline is None or time.monotonic() < deadline:
            read_only = verify_next
            verify_next = False
            if read_only:
                fallback_used = True
                self.log("Rechecking VPN readiness with one read-only stock UI inspection")
                window = self.observe(verification_only=True)
            else:
                window = self.observe()
                if not window and not fallback_used and not ads:
                    verify_next = (self.last_observation_error or "").rsplit(": ", 1)[-1] in {
                        "ui_reader_epoch_unreadable", "ui_reader_timeout", "stock_dump_no_xml"}
            observed_at = time.monotonic()
            if deadline is not None and observed_at >= deadline:
                break
            if window:
                # A partial application hierarchy is common while a WebView
                # is attaching. It is not a reader failure. Keep the serialized
                # reader warm and await a complete window, never launch a
                # competing stock dump or act on a partial app view.
                if (not ads and window.get("package") == self.package
                        and application_hierarchy_missing(window) and not is_crash_dialog(window)):
                    time.sleep(min(POLL_SECONDS, max(0, deadline - time.monotonic())) if deadline is not None else POLL_SECONDS)
                    continue
                # A stopped test task can leave HOME in front after Connect.
                # Resume only the assigned task once. Never tap the launcher,
                # replay Connect, or consider the old permission alone sufficient.
                focus = self.vpn_return_focus(window) if not ads else None
                if (not read_only and not ads and resumed is None and focus
                        and window.get("package") != self.package
                        and window.get("package") not in (*AD_LANDING_PACKAGES, VPN_PACKAGE)
                        and not is_ad(window) and not is_crash_dialog(window)
                        and not is_terms(window) and not is_notification(window)
                        and not is_notification_shade(window)
                        and self.is_home_window(window) and self.current_vpn_user(focus[0])
                        and recent()):
                    resumed = focus
                    self.device.app_open()
                    self.invalidate_idle_monitor()
                    self.log("Resumed assigned app after returning to Android HOME during VPN verification")
                    time.sleep(min(POLL_SECONDS, max(0, deadline - time.monotonic())) if deadline is not None else POLL_SECONDS)
                    continue
                if window.get("package") == VPN_PACKAGE:
                    if not read_only:
                        self.respond_to_vpn(window, deadline)
                    time.sleep(min(POLL_SECONDS, max(0, deadline - time.monotonic())) if deadline is not None else POLL_SECONDS)
                    continue
                last_loading = is_loading(window, self.package)
                if last_loading and not loading_logged:
                    self.log("Waiting for app server list loading to finish")
                    loading_logged = True
                handled = resumed is None and not read_only and (
                    (last_loading and ads and self.service_missing_ad_close(window))
                    or (not last_loading and self.service_dialog(window, vpn=True, ads=ads)))
                self.check_target_crash()
                # After any click, obtain a fresh hierarchy before declaring authorization.
                expected_window = (window.get("package") == self.package
                                   or not ads and window.get("package") in AD_LANDING_PACKAGES)
                if self.vpn_consent_focus is not None:
                    expected_window = (window.get("package") == self.package
                                       and self.vpn_return_focus(window) == self.vpn_consent_focus
                                       and self.current_vpn_user(self.vpn_consent_focus[0]))
                unobstructed = (not last_loading and expected_window and not is_crash_dialog(window)
                                and not application_hierarchy_missing(window)
                                and not is_terms(window) and not is_notification(window)
                                and (not ads or not is_blocking_ad(window, self.package)))
                if not handled and unobstructed and not window.get("truncated"):
                    supplied = window.get("focus_observation") is not None
                    if not ads and supplied and not focus:
                        # Neither a partial hierarchy nor a different user can confirm a grant.
                        pass
                    elif (resumed is None and not route_required
                          and (ads or window.get("package") != self.package or is_ad_activity(window)
                               or not self.vpn_status_labels(window) & DISCONNECTED_WORDS)):
                        checked = True
                        if self.vpn_allowed() and (deadline is None or time.monotonic() < deadline):
                            self.log("Android VPN permission confirmed (including previously authorized apps)")
                            return
                    elif ((resumed is None or focus == resumed) and self.route_view(window, focus) and recent()):
                        # A crash can return to a normal-looking main activity.
                        # Query on the first clean frame, even when it says Connected.
                        if not route_required:
                            route_required = True
                            cutoff = time.monotonic() + 30
                            deadline = min(deadline, cutoff) if deadline is not None else cutoff
                            self.log("Waiting for the assigned VPN route after task or connection loss")
                        route = self.returned_vpn_route()
                        status = self.vpn_status_labels(window)
                        # A positive reply can coincide with a task change.
                        # Refresh before the grant when the app is transitioning.
                        transient = status & (CONNECT_WORDS | DISCONNECTED_WORDS)
                        if route and transient and recent():
                            time.sleep(min(POLL_SECONDS, max(0, deadline - time.monotonic())))
                        refresh = transient or not recent()
                        if route and (not refresh or self.confirm_route_view(focus, deadline)):
                            if refresh:
                                observed_at = time.monotonic()
                            if self.current_vpn_user(focus[0]) and time.monotonic() < deadline:
                                checked = True
                                if self.vpn_allowed() and (recent() or self.confirm_route_view(focus, deadline)):
                                    self.log("Assigned app and VPN permission confirmed after HOME" if resumed
                                             else "Assigned VPN route and grant confirmed after status change")
                                    return
            time.sleep(min(POLL_SECONDS, max(0, deadline - time.monotonic())) if deadline is not None else POLL_SECONDS)
        if route_required and not checked:
            raise RuntimeError("The assigned VPN route could not be verified after task or connection loss")
        if last_loading:
            raise RuntimeError("App server list loading did not finish before the configured wait ended")
        if not checked:
            raise RuntimeError("No readable, unobstructed app window for VPN readiness verification")
        if self.last_permission_error:
            raise RuntimeError("Android VPN permission state could not be read")
        raise RuntimeError("Android VPN permission was not confirmed before the configured wait ended")

    def cleanup(self):
        self.service_crash_once()
        close_error = None
        try:
            self.device.app_close()
            self.log("App closed")
        except RuntimeError as error:
            close_error = error
            self.log("App close failed; attempting explicit package clear: " + str(error))
        # pm clear also force-stops the pinned package. Do not skip it because a
        # separate force-stop readback timed out.
        result = self.device.clear_data(self.package, user=self.user)
        if str(result).strip() != "Success":
            raise RuntimeError("Android did not confirm clearing app data: " + str(result))
        if close_error:
            self.log("App close recovered by Android pm clear")
        self.log("App data cleared; next cycle is scheduled by the panel")

    def run(self):
        self.device.configure_run(package=self.package)
        self.vpn_consent_focus = None
        self.vpn_pending = False
        self.vpn_wait_reasons.clear()
        self.ad_skip_pending = False
        self.post_dwell_resume = self.recent_ad_focus = None
        self.return_pending = False
        self.post_connect_dwell_active = False
        self.post_connect_dwell_complete = False
        self.observed_post_connect_ad = None
        self.ad_progress_wait = None
        self.ad_progress_blocked = False
        self.last_ad_controls_digest = None
        self.last_ad_controls_at = float("-inf")
        failure = None
        skip_cleanup = False
        self.vpn_route_observed = False
        try:
            if self.resume_after_license:
                self.resume_after_license = False
                self.log("Continuing the assigned session after Play returned to the app")
            else:
                if COLD_START_APP:
                    self.device.app_close()
                    self.log("Existing app instance closed before launch; app data preserved")
                self.device.app_open()
                self.log("App opened: " + self.package)
            self.vpn_setup = True
            try:
                ready = self.prepare_screen(DIALOG_READY_SECONDS, blocking_ads_only=True)
                if (self.vpn_consent_focus is not None and self.connect_control(ready) is None
                        and self.sample_vpn_route() is True):
                    self.log("Assigned VPN already connected after startup consent")
                else:
                    self.connect(ready)
                # This flag authorizes the existing post-Connect return
                # handlers. It now denotes the acknowledged connection stage,
                # rather than time spent in a blind random dwell.
                self.post_connect_dwell_complete = True
                connected = self.await_connected_ready()
            finally:
                self.vpn_setup = False
        except (AttemptExpired, PlayLicenseRequired):
            # Never close or clear an app blocked on a licensing decision.
            # No device calls are allowed after the attempt deadline either.
            skip_cleanup = True
            raise
        except Exception as error:
            failure = error
            self.log("Cycle failed: " + type(error).__name__ + ": " + str(error))
        finally:
            if not skip_cleanup and self.vpn_pending:
                self.log("VPN authorization unresolved; app data preserved")
            elif not skip_cleanup:
                try:
                    self.cleanup()
                except PlayLicenseRequired:
                    raise
                except Exception as error:
                    failure = failure or error
                    self.log("Cleanup failed: " + type(error).__name__ + ": " + str(error))
        if failure:
            raise failure
        self.check_target_crash()
        # The app attempt has ended. A committed native maintenance request
        # must finish under its own lifecycle lock before a new app can start.
        if getattr(self, "_timed_attempt", False):
            signal.setitimer(signal.ITIMER_REAL, 0)
        if connected is False:
            # Offline app coverage is complete. It cannot authorize the
            # maintenance reserved for a verified online run.
            self.log("QA app cycle completed: outcome=offline vpn=unavailable cleanup=confirmed")
            return
        self.regenerate_after_success()
        self.log("QA cycle completed successfully")

    def regenerate_after_success(self):
        if not REGENERATE_ENABLED:
            return False
        validate_regeneration_settings()
        low, high = REGENERATE_RANDOM_RANGE
        selected = random.randint(low, high)
        self.log(f"Regeneration draw: {selected} (range {low}..{high}; trigger {REGENERATE_TRIGGER})")
        if selected != REGENERATE_TRIGGER:
            return False
        # Keep this key across transport/recovery attempts. The host persists a
        # receipt so a lost response cannot request a second identity rotation.
        operation_key = uuid.uuid4().hex
        self.log("Official Xenoid regenerate selected; waiting for Android reload")
        cache_packages = list(dict.fromkeys(GOOGLE_CACHE_PACKAGES))
        post_cache = ({"packages": cache_packages, "user": GOOGLE_CACHE_USER,
                       "timeout": GOOGLE_CACHE_TIMEOUT} if cache_packages else None)
        post_google = ({"clear_packages": list(dict.fromkeys(GOOGLE_DATA_PACKAGES)),
                        "user": GOOGLE_CACHE_USER, "delay_seconds": GOOGLE_RESET_DELAY_SECONDS,
                        "timeout": GOOGLE_RESET_TIMEOUT} if GOOGLE_DATA_RESET_ENABLED else None)
        while True:
            try:
                self.invalidate_idle_monitor()
                options = {"post_cache": post_cache}
                if post_google is not None:
                    options["post_google"] = post_google
                if UI_PREFERENCES and UI_PREFERENCES.get("enabled", True):
                    options["post_preferences"] = UI_PREFERENCES
                result = self.device.regenerate(timeout=REGENERATE_TIMEOUT, operation_key=operation_key, **options)
                required = ("ok", "native_ready", "profile_ready", "container_id_preserved",
                            "instance_id_preserved", "resource_tag_preserved", "identities_changed",
                            "input_ready", "foreground_ready")
                if (not isinstance(result, dict) or result.get("phase") != "committed"
                        or result.get("runtimeOnly") is not True or result.get("containerRecreated") is not False
                        or any(result.get(key) is not True for key in required)):
                    raise RuntimeError("Official regeneration readiness was not confirmed")
                if post_cache is not None:
                    cleanup = result.get("cache_cleanup")
                    if (not isinstance(cleanup, dict) or cleanup.get("ok") is not True
                            or cleanup.get("cache_only") is not True
                            or cleanup.get("data_cleared") is not False
                            or cleanup.get("packages") != cache_packages
                            or cleanup.get("user") != GOOGLE_CACHE_USER):
                        raise RuntimeError("regeneration_post_cache_pending: cache-only proof was not confirmed")
                    for package in cache_packages:
                        self.log("Google cache cleared (cache only): " + package)
                if post_google is not None:
                    reset = result.get("google_reset")
                    if (not isinstance(reset, dict) or reset.get("ok") is not True
                            or reset.get("data_cleared") is not True
                            or reset.get("packages") != post_google["clear_packages"]
                            or reset.get("registration_enabled") is not True
                            or reset.get("checkin_requested") is not True
                            or ("com.google.android.gms" in post_google["clear_packages"]
                                and (reset.get("identity_mode") != "provider-managed"
                                     or reset.get("offline_marker_retired") is not True))):
                        raise RuntimeError("regeneration_post_google_pending: data reset and microG registration were not confirmed")
                    self.log("Google app data cleared after cache; microG device registration enabled and check-in requested")
                if UI_PREFERENCES and UI_PREFERENCES.get("enabled", True):
                    preferences = result.get("ui_preferences")
                    if (not isinstance(preferences, dict) or preferences.get("ok") is not True
                            or preferences.get("verified") is not True):
                        raise RuntimeError("regeneration_user_preferences_pending: effective settings were not verified")
                    self.log("New Android regional, font and theme preferences verified after GEN")
                break
            except (RuntimeError, OSError) as error:
                self.log("Regeneration waiting: " + str(error))
                # No UI/ADB crash probing while an identity transaction may be
                # pending. Resume the same recorded operation after this pause.
                retry_seconds = (GOOGLE_CACHE_RETRY_SECONDS
                                 if "regeneration_post_cache_pending" in str(error)
                                 else REGENERATE_RETRY_SECONDS)
                time.sleep(retry_seconds)
        # Once the native operation commits, bound resource restoration too.
        # An expiry here can only return to the supervisor, never redraw.
        if getattr(self, "_timed_attempt", False):
            signal.setitimer(signal.ITIMER_REAL, ATTEMPT_TIMEOUT_SECONDS)
        # The official restart replays the regenerated native display profile.
        # Restore the administrator's script settings after that replay finishes.
        # A display retry must not invoke regenerate again or draw a new number.
        while True:
            try:
                configure_resources(self.device)
                break
            except (RuntimeError, OSError) as error:
                self.log("Waiting to restore display after regeneration: " + str(error))
                time.sleep(REGENERATE_RETRY_SECONDS)
        self.log("Official Xenoid regeneration committed; Android reload and display settings verified")
        self.invalidate_idle_monitor()
        return True


def validate_regeneration_settings():
    if type(REGENERATE_ENABLED) is not bool:
        raise ValueError("REGENERATE_ENABLED must be Boolean")
    if not REGENERATE_ENABLED:
        return
    if UI_PREFERENCES is not None and (
            not isinstance(UI_PREFERENCES, dict)
            or type(UI_PREFERENCES.get("enabled", True)) is not bool):
        raise ValueError("UI_PREFERENCES must be None or an object with a Boolean enabled setting")
    if type(GOOGLE_DATA_RESET_ENABLED) is not bool:
        raise ValueError("GOOGLE_DATA_RESET_ENABLED must be Boolean")
    if GOOGLE_DATA_RESET_ENABLED:
        if (not isinstance(GOOGLE_DATA_PACKAGES, (tuple, list)) or not GOOGLE_DATA_PACKAGES
                or any(not isinstance(p, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*", p)
                       for p in GOOGLE_DATA_PACKAGES)):
            raise ValueError("GOOGLE_DATA_PACKAGES must contain Android package names")
        if (type(GOOGLE_RESET_DELAY_SECONDS) not in (int, float)
                or not math.isfinite(GOOGLE_RESET_DELAY_SECONDS) or GOOGLE_RESET_DELAY_SECONDS < 0
                or type(GOOGLE_RESET_TIMEOUT) is not int or GOOGLE_RESET_TIMEOUT < 0):
            raise ValueError("Invalid Google reset timing")
    if (not isinstance(REGENERATE_RANDOM_RANGE, (tuple, list)) or len(REGENERATE_RANDOM_RANGE) != 2
            or any(type(value) is not int for value in REGENERATE_RANDOM_RANGE)
            or REGENERATE_RANDOM_RANGE[0] > REGENERATE_RANDOM_RANGE[1]
            or type(REGENERATE_TRIGGER) is not int
            or not REGENERATE_RANDOM_RANGE[0] <= REGENERATE_TRIGGER <= REGENERATE_RANDOM_RANGE[1]):
        raise ValueError("Use an integer regeneration range and a trigger inside that range")
    if type(REGENERATE_TIMEOUT) is not int or REGENERATE_TIMEOUT < 0:
        raise ValueError("REGENERATE_TIMEOUT must be a nonnegative integer; 0 is unlimited")
    if (type(REGENERATE_RETRY_SECONDS) not in (int, float)
            or not math.isfinite(REGENERATE_RETRY_SECONDS) or REGENERATE_RETRY_SECONDS < 0):
        raise ValueError("REGENERATE_RETRY_SECONDS must be a nonnegative finite number")
    if (not isinstance(GOOGLE_CACHE_PACKAGES, (tuple, list))
            or any(not isinstance(package, str) or re.fullmatch(
                r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*", package) is None
                   for package in GOOGLE_CACHE_PACKAGES)):
        raise ValueError("GOOGLE_CACHE_PACKAGES must contain valid Android package names")
    if not (GOOGLE_CACHE_USER == "current" or type(GOOGLE_CACHE_USER) is int and GOOGLE_CACHE_USER >= 0):
        raise ValueError("GOOGLE_CACHE_USER must be current or a nonnegative Android user")
    if type(GOOGLE_CACHE_TIMEOUT) is not int or GOOGLE_CACHE_TIMEOUT < 0:
        raise ValueError("GOOGLE_CACHE_TIMEOUT must be a nonnegative integer; 0 is unlimited")
    if (type(GOOGLE_CACHE_RETRY_SECONDS) not in (int, float)
            or not math.isfinite(GOOGLE_CACHE_RETRY_SECONDS) or GOOGLE_CACHE_RETRY_SECONDS < 0):
        raise ValueError("GOOGLE_CACHE_RETRY_SECONDS must be a nonnegative finite number")


def display_state(device):
    size = device.adb(["shell", "wm", "size"])
    density = device.adb(["shell", "wm", "density"])
    physical_size = re.findall(r"(?m)^Physical size:\s*(\d+)x(\d+)\s*$", size)
    override_size = re.findall(r"(?m)^Override size:\s*(\d+)x(\d+)\s*$", size)
    physical_density = re.findall(r"(?m)^Physical density:\s*(\d+)\s*$", density)
    override_density = re.findall(r"(?m)^Override density:\s*(\d+)\s*$", density)
    if len(physical_size) != 1 or len(physical_density) != 1 or len(override_size) > 1 or len(override_density) > 1:
        raise RuntimeError("Android did not report one physical display size and density")
    native_size = tuple(map(int, physical_size[0]))
    native_density = int(physical_density[0])
    custom_size = tuple(map(int, override_size[0])) if override_size else None
    custom_density = int(override_density[0]) if override_density else None
    if min(*native_size, native_density) <= 0:
        raise RuntimeError("Android returned an invalid physical display")
    return {"physical_size": native_size, "physical_density": native_density,
            "override_size": custom_size, "override_density": custom_density,
            "size": custom_size or native_size, "density": custom_density or native_density}


def configure_resources(device):
    if DISPLAY_FPS is None and DISPLAY_SCALE is None:
        result = device.apply_resource_defaults()
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise RuntimeError("Central device resource settings were not confirmed")
        device.log("Display settings inherited from the panel and applied device profile")
        return result
    # An explicit legacy override changes only the selected settings, avoiding
    # a temporary central FPS apply followed by another graphics restart.
    if DISPLAY_FPS is not None:
        device.set_frame_rate(DISPLAY_FPS, timeout=DISPLAY_SETUP_TIMEOUT)
        device.log("Display frame rate configured: " + ("native" if DISPLAY_FPS == 0 else str(DISPLAY_FPS) + " FPS"))
    return configure_display(device, DISPLAY_SCALE)


def configure_display(device, scale):
    """Apply a source-configured display scale once; retain the true physical base."""
    if scale is None:
        return {"preserved": True, "changed": False}
    minimum = scale == "minimum"
    if minimum:
        if (type(MIN_DISPLAY_SIDE) is not int or MIN_DISPLAY_SIDE <= 0
                or type(MIN_DISPLAY_DPI) is not int or MIN_DISPLAY_DPI <= 0):
            raise ValueError("MIN_DISPLAY_SIDE and MIN_DISPLAY_DPI must be positive integers")
    else:
        if type(scale) not in (int, float):
            raise ValueError("DISPLAY_SCALE must be 'minimum', None or a positive finite number")
        try:
            valid_scale = math.isfinite(scale) and scale > 0
        except OverflowError:
            valid_scale = False
        if not valid_scale:
            raise ValueError("DISPLAY_SCALE must be 'minimum', None or a positive finite number")
    before = display_state(device)
    # Read and retain both physical values before any write. wm keeps reporting
    # these originals even when a previous cycle has already installed overrides.
    physical_size = before["physical_size"]
    physical_density = before["physical_density"]
    factor = max(MIN_DISPLAY_SIDE / value for value in physical_size) if minimum else scale
    products = [value * factor for value in (*physical_size, physical_density)]
    if not all(math.isfinite(value) for value in products):
        raise ValueError("DISPLAY_SCALE produces invalid display dimensions")
    minimum_even = max(2, ((MIN_DISPLAY_SIDE + 1) // 2) * 2) if minimum else 2
    desired_size = tuple(max(minimum_even, int(round(value / 2)) * 2) for value in products[:2])
    desired_density = MIN_DISPLAY_DPI if minimum else max(1, int(round(products[2])))
    native = not minimum and scale == 1
    if native:
        # Reset keeps the exact physical dimensions (which need not be even).
        desired_size, desired_density = physical_size, physical_density
    commands = []
    if native:
        if before["override_size"] is not None:
            commands.append((["shell", "wm", "size", "reset"], "size"))
        if before["override_density"] is not None:
            commands.append((["shell", "wm", "density", "reset"], "density"))
    else:
        if before["size"] != desired_size:
            commands.append((["shell", "wm", "size", f"{desired_size[0]}x{desired_size[1]}"], "size"))
        if before["density"] != desired_density:
            commands.append((["shell", "wm", "density", str(desired_density)], "density"))
    attempted = []
    try:
        for command, kind in commands:
            attempted.append(kind)
            device.adb(command)
        after = display_state(device) if commands else before
        if after["size"] != desired_size or after["density"] != desired_density:
            raise RuntimeError("Android display override did not match the requested scale")
    except Exception:
        # A failed second wm command must not leave a half-applied configuration.
        for kind in reversed(attempted):
            original = before["override_size"] if kind == "size" else before["override_density"]
            value = (f"{original[0]}x{original[1]}" if kind == "size" and original is not None
                     else str(original) if original is not None else "reset")
            try:
                device.adb(["shell", "wm", kind, value])
            except Exception as rollback_error:
                device.log("Display rollback needs attention: " + str(rollback_error))
        raise
    summary = {"preserved": False, "changed": bool(commands), "scale": scale,
               "physical_size": physical_size, "physical_density": physical_density,
               "effective_size": desired_size, "effective_density": desired_density}
    device.log("Display scale " + str(scale) + ": "
               + f"{physical_size[0]}x{physical_size[1]}@{physical_density} -> "
               + f"{desired_size[0]}x{desired_size[1]}@{desired_density}"
               + (" (updated)" if commands else " (already applied)"))
    return summary


class VPNRouteUnavailable(RuntimeError):
    """Android did not confirm the assigned VPN route at the final check."""


class AttemptExpired(BaseException):
    """Leave nested SDK and UI retry handlers without replaying an action."""


def expire_attempt(signum, frame):
    # The monotonic guard may win just before SIGALRM. Cancel the competing
    # alarm before unwinding so it cannot interrupt the retry exit/logging.
    signal.setitimer(signal.ITIMER_REAL, 0)
    raise AttemptExpired()


def run_attempt(device):
    started = time.monotonic()
    pending_license = False
    try:
        cycle = Cycle(device, "")
        cycle._timed_attempt = True
        cycle._attempt_deadline = started + ATTEMPT_TIMEOUT_SECONDS
        try:
            cycle.service_crash_once()
        except PlayLicenseRequired:
            pending_license = True
        # The assignment is the only source of the target; never use foreground fallback.
        device.configure_run(package=None, verify_apk=True)
        device.log(f"QA app deadline armed for {ATTEMPT_TIMEOUT_SECONDS}s")
        package = device.app_package()
        if not isinstance(package, str) or not package:
            raise ValueError("The device has no resolvable assigned APK")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*", package):
            raise ValueError("Invalid target app package")
        if (len(START_WAIT_SECONDS) != 2 or any(type(value) is not int for value in START_WAIT_SECONDS)
                or START_WAIT_SECONDS[0] < 0
                or START_WAIT_SECONDS[1] < START_WAIT_SECONDS[0] or POLL_SECONDS <= 0
                or CRASH_POLL_SECONDS <= 0 or FAILED_CYCLE_BACKOFF_SECONDS < 0
                or any(type(value) not in (int, float) or not math.isfinite(value) or value < 0
                       for value in (AFTER_AD_WAIT_SECONDS, CONNECTED_WAIT_SECONDS,
                                     AD_PROGRESS_WAIT_SECONDS, AD_PROGRESS_STALL_SECONDS, AD_FINAL_READY_VERIFY_SECONDS,
                                     AD_CONTROL_LOG_INTERVAL_SECONDS))
                or type(AD_LANDING_REQUIRE_OBSERVED_AD) is not bool
                or type(PASSIVE_WAIT_PERIODIC_UI) is not bool
                or type(AD_SKIP_SAME_STATE_ATTEMPT_LIMIT) is not int or AD_SKIP_SAME_STATE_ATTEMPT_LIMIT < 0
                or any(type(value) not in (int, float) or not math.isfinite(value) or value <= 0
                       for value in (AD_STATE_POLL_SECONDS, AD_COUNTDOWN_RECHECK_SECONDS,
                                     VPN_ROUTE_GRACE_SECONDS, VPN_ROUTE_POLL_SECONDS, VPN_ROUTE_VIEW_SECONDS,
                                     CONNECTED_QUIET_SECONDS, CONNECTED_ROUTE_POLL_SECONDS))
                or type(AD_COUNTDOWN_TOP_FRACTION) not in (int, float)
                or not 0 < AD_COUNTDOWN_TOP_FRACTION <= 1):
            raise ValueError("Invalid script timing settings")
        validate_regeneration_settings()
        cycle.package = package
        if pending_license:
            options = {"windows": True}
            if UI_INSPECTION_PRIORITY is not None:
                options["priority"] = UI_INSPECTION_PRIORITY
            cycle.await_license_result(options)
            cycle.resume_after_license = True
            pending_license = False
        configure_resources(device)
        cycle.run()
    except (Exception, AttemptExpired) as error:
        # Preserve a license hold even if assignment validation failed or expired.
        if pending_license or isinstance(error, PlayLicenseRequired):
            device.log("QA blocked: Google Play license check requires attention. "
                       "App data preserved. Resolve in Google Play, then restart this device's loop.")
            raise SystemExit(LICENSE_BLOCKED_EXIT_CODE) from None
        if isinstance(error, AttemptExpired):
            raise
        device.log("QA attempt failed: " + type(error).__name__ + ": " + str(error))
        if not CONTINUE_AFTER_CYCLE_ERROR:
            raise
        # Leave a short pause for immediate failures. Never add another
        # five-minute wait or issue device requests after a failed attempt.
        remaining = max(0, ATTEMPT_TIMEOUT_SECONDS - (time.monotonic() - started))
        delay = min(FAILED_CYCLE_BACKOFF_SECONDS, max(0, remaining - 1))
        device.log(f"Retry requested after {delay:g}s. This attempt is not successful")
        if delay:
            time.sleep(delay)
        raise SystemExit(RETRY_EXIT_CODE)


def main():
    # One main thread and one timer per sandbox. Unlike the terminal worker
    # timeout, exit 75 keeps the same run scheduled for a fresh iteration.
    device = Device()
    previous = signal.signal(signal.SIGALRM, expire_attempt)
    try:
        signal.setitimer(signal.ITIMER_REAL, ATTEMPT_TIMEOUT_SECONDS)
        run_attempt(device)
    except AttemptExpired:
        signal.setitimer(signal.ITIMER_REAL, 0)
        device.log(f"QA attempt failed: app deadline reached after {ATTEMPT_TIMEOUT_SECONDS}s")
        raise SystemExit(RETRY_EXIT_CODE)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


if __name__ == "__main__":
    main()
