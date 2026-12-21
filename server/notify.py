"""
Telling you a run is done, and switching the PC off afterwards.

Both use what every Windows PC already has (PowerShell and `shutdown`), so nothing new is installed.
On other systems they do nothing and say so.
"""

from __future__ import annotations

import base64
import subprocess
import sys
from xml.sax.saxutils import escape

# Windows only shows a notification from a program it knows. PowerShell is known on every PC,
# so the notification says it comes from Windows PowerShell, with FrameAligner in the title.
_SENDER = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
SHUTDOWN_DELAY = 120  # seconds to change your mind
WINDOWS = sys.platform == "win32"


def _run(cmd: list, wait: bool = False) -> bool:
    """Start a Windows command with no window. Replaced in tests."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        if wait:
            return subprocess.run(cmd, creationflags=flags, capture_output=True, timeout=20).returncode == 0
        subprocess.Popen(cmd, creationflags=flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def toast_script(title: str, body: str) -> str:
    """The PowerShell that shows one notification. Text is escaped for the XML and for PowerShell."""
    xml = (
        '<toast><visual><binding template="ToastGeneric">'
        f"<text>{escape(title)}</text><text>{escape(body)}</text>"
        "</binding></visual><audio silent=\"true\"/></toast>"
    ).replace("'", "''")
    return "\n".join([
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null",
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null",
        "$x = New-Object Windows.Data.Xml.Dom.XmlDocument",
        f"$x.LoadXml('{xml}')",
        "$t = New-Object Windows.UI.Notifications.ToastNotification $x",
        f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{_SENDER}').Show($t)",
    ])


def windows_notification(title: str, body: str) -> bool:
    """Show a Windows notification. False where there is no Windows to show it."""
    if not WINDOWS:
        return False
    encoded = base64.b64encode(toast_script(title, body).encode("utf-16-le")).decode()
    # Windows PowerShell 5, which every Windows 10 and 11 PC has, can reach the notification system
    return _run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded])


def schedule_shutdown(message: str, delay: int = SHUTDOWN_DELAY) -> bool:
    """Ask Windows to shut down after `delay` seconds. Windows keeps the countdown, so it happens even if FrameAligner closes."""
    if not WINDOWS:
        return False
    return _run(["shutdown", "/s", "/t", str(int(delay)), "/c", message[:500]], wait=True)


def cancel_shutdown() -> bool:
    if not WINDOWS:
        return False
    return _run(["shutdown", "/a"], wait=True)
