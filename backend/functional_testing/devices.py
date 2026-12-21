"""Device profiles for a testing session.

These are **browser emulation**: the same desktop browser engine with a phone's or tablet's screen size, pixel ratio,
touch input and user-agent string. They find layout, responsiveness and touch-target problems at that screen. They are not
native Android or iOS application testing and do not exercise a real device's operating system, keyboard or browser engine.
The names after ``playwright`` are Playwright device descriptors, resolved in the browser process.
"""

NOTE = "Browser emulation is not native mobile application testing."

PROFILES = {
    "desktop": {"label": "Desktop", "descriptor": None, "viewport": (1440, 900), "touch": False},
    "android": {"label": "Android phone (Pixel 7 emulation)", "descriptor": "Pixel 7", "viewport": (412, 839), "touch": True},
    "iphone": {"label": "iPhone (iPhone 14 emulation)", "descriptor": "iPhone 14", "viewport": (390, 664), "touch": True},
    "tablet": {"label": "Tablet (iPad emulation)", "descriptor": "iPad (gen 7)", "viewport": (810, 1080), "touch": True},
}
DEFAULT = "desktop"


def label(key):
    return PROFILES.get(key or DEFAULT, PROFILES[DEFAULT])["label"]
