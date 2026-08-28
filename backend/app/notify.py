"""Windows system notifications — appear on lock screen and above all apps."""

from __future__ import annotations

import sys
import threading
from typing import Any


def send_windows_toast(title: str, message: str, fields: list[dict[str, Any]] | None = None) -> None:
    """Show a real Windows Toast notification. Works on lock screen and above all apps."""
    if sys.platform != "win32":
        return

    def _show() -> None:
        try:
            from win11toast import toast  # type: ignore[import]
            toast(
                title,
                message,
                app_id="Web Control",
                duration="long",
                audio="ms-winsoundevent:Notification.Default",
            )
        except Exception:  # noqa: BLE001
            # Fallback: PowerShell balloon tip
            import subprocess
            safe_title = title.replace('"', "'")
            safe_msg = message.replace('"', "'")
            ps = f"""
Add-Type -AssemblyName System.Windows.Forms
$n = New-Object System.Windows.Forms.NotifyIcon
$n.Icon = [System.Drawing.SystemIcons]::Information
$n.BalloonTipIcon = "Info"
$n.BalloonTipTitle = "{safe_title}"
$n.BalloonTipText = "{safe_msg}"
$n.Visible = $true
$n.ShowBalloonTip(30000)
Start-Sleep -Seconds 31
$n.Dispose()
"""
            subprocess.Popen(
                ["powershell", "-WindowStyle", "Hidden", "-NonInteractive", "-Command", ps],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )

    # Run in background thread so it doesn't block the request
    threading.Thread(target=_show, daemon=True).start()
