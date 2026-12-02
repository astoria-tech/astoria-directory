"""Optional status push to the fleet's uptime-kuma. No-op unless KUMA_PUSH_URL is set
(gitignored .notify.env), so it never breaks a run that lacks the URL. `status` is
"up" (a healthy heartbeat — confirms the job ran) or "down" (this run needs a human:
a rollback or a dirty-tree abort). A push monitor that hears nothing for its window
goes DOWN on its own, so a hard crash is still caught."""
import os
import urllib.parse
import urllib.request


def push(msg, status="up"):
    url = os.environ.get("KUMA_PUSH_URL")
    if not url:
        return False
    try:
        urllib.request.urlopen(
            f"{url}?status={status}&msg={urllib.parse.quote(msg[:200])}", timeout=10)
        return True
    except Exception:  # noqa: BLE001 — optional heartbeat; never break the caller
        return False
