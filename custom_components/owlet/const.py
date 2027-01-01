"""Constants for the Owlet Smart Sock integration."""

from datetime import timedelta

DOMAIN = "owlet"

CONF_OWLET_EXPIRY = "expiry"
CONF_OWLET_REFRESH = "refresh"

SUPPORTED_VERSIONS = [2, 3]
POLLING_INTERVAL = 5
MANUFACTURER = "Owlet Baby Care"
SLEEP_STATES = {0: "unknown", 1: "awake", 8: "light_sleep", 15: "deep_sleep"}

# Owlet app API, used read-only for the predicted sleep window.
ACCOUNTS_API = {
    "world": "https://accounts.owletdata.com/v2",
    "europe": "https://accounts.eu.owletdata.com/v2",
}
FIREBASE_TOKEN_URL = "https://securetoken.googleapis.com/v1/token"
ANDROID_HEADERS = {
    "X-Android-Package": "com.owletcare.owletcare",
    "X-Android-Cert": "2A3BC26DB0B8B0792DBE28E6FFDC2598F9B12B74",
}
SLEEP_WINDOW_INTERVAL = timedelta(minutes=5)
