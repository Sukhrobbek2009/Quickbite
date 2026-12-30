"""Shows the mini app in a normal browser, with a pretend user and kitchen.

Run: .venv/bin/python preview.py
It needs no token, sends nothing to Telegram and never touches quickbite.db.
"""

import asyncio
import hashlib
import hmac
import itertools
import json
import tempfile
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlencode

from aiogram import Bot
from aiogram.methods import SendMessage
from aiogram.types import Chat, Message

import messages
import rules
import storage
import web

TOKEN = "123:preview"
PORT = 8081
KITCHEN_STEP_SECONDS = 8


class PretendBot(Bot):
    """Answers like Telegram but sends nothing."""
    numbers = itertools.count(1)

    async def __call__(self, method, request_timeout=None):
        if isinstance(method, SendMessage):
            chat = Chat(id=method.chat_id, type="private")
            return Message(message_id=next(self.numbers), date=datetime.now(), chat=chat, text=method.text)
        return True


def sign_in(user):
    """Make the signed text that Telegram normally gives to the app."""
    fields = {"auth_date": str(int(time.time())), "user": json.dumps(user)}
    text = "\n".join(f"{key}={fields[key]}" for key in sorted(fields))
    secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, text.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


async def pretend_kitchen(bot):
    while True:
        await asyncio.sleep(KITCHEN_STEP_SECONDS)
        for order in storage.active_orders():
            storage.change_status(order["id"], order["status"], rules.next_status(order["status"]))
            await messages.update_customer(bot, order["id"])


async def main():
    with tempfile.TemporaryDirectory() as folder:
        storage.DB_PATH = Path(folder) / "preview.db"
        storage.setup()
        bot = PretendBot(TOKEN)
        server = await web.start_server(web.create_app(bot, None, None), PORT)
        login = quote(sign_in({"id": 7, "first_name": "Ali", "last_name": "Karimov", "username": "preview"}))
        print(f"Open this address in your browser. Press Ctrl+C to stop.\n\n"
              f"http://localhost:{PORT}/#tgWebAppData={login}&tgWebAppVersion=8.0&tgWebAppPlatform=web\n", flush=True)
        try:
            await pretend_kitchen(bot)
        finally:
            await server.cleanup()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
