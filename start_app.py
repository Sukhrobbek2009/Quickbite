"""Starts the bot together with the mini app. Run: .venv/bin/python start_app.py

Telegram opens a mini app only from an https:// address. The program cloudflared
makes a temporary one that leads to this computer while this command is running.
"""

import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from dotenv import load_dotenv

FOLDER = Path(__file__).parent


def main():
    load_dotenv(FOLDER / ".env")
    port = os.getenv("PORT", "8080")
    local = FOLDER / "tools" / "cloudflared"
    program = str(local) if local.exists() else shutil.which("cloudflared")
    if not program:
        raise SystemExit("cloudflared is missing. See 'Turn on the mini app' in README.md.")
    tunnel = subprocess.Popen(
        [program, "tunnel", "--url", f"http://localhost:{port}"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        url = None
        for line in tunnel.stdout:
            found = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line)
            if found:
                url = found.group()
                break
        if url is None:
            raise SystemExit("cloudflared could not make an address. Check your internet and try again.")
        # Keep reading, or cloudflared stops when its output is full.
        threading.Thread(target=lambda: [None for _ in tunnel.stdout], daemon=True).start()
        print(f"Mini app address for this run: {url}", flush=True)
        subprocess.run([sys.executable, str(FOLDER / "bot.py")], env={**os.environ, "WEBAPP_URL": url})
    except KeyboardInterrupt:
        pass
    finally:
        tunnel.terminate()


if __name__ == "__main__":
    main()
