"""Telegram sign-in on its own thread. Callbacks arrive on that thread."""
import asyncio
import secrets
import socket
import threading

from telethon import errors

from . import config as cf
from .telegram import client, find_or_create_channel


class Login:
    def __init__(self, on_qr, on_password, on_done, on_error):
        self.on_qr, self.on_password, self.on_done, self.on_error = on_qr, on_password, on_done, on_error
        self.loop = asyncio.new_event_loop()
        self.c = self.qr = self.sent = None
        self.phone = ""
        threading.Thread(target=self.loop.run_forever, daemon=True).start()

    def _go(self, coro):
        async def guard():
            try:
                await coro
            except asyncio.CancelledError:
                raise
            except errors.SessionPasswordNeededError:
                self.on_password()
            except Exception as e:
                self.on_error(friendly(e))
        return asyncio.run_coroutine_threadsafe(guard(), self.loop)

    def start(self, api_id, api_hash):
        self.cfg = dict(api_id=int(api_id), api_hash=api_hash)
        self.qr = self._go(self._start())

    async def _start(self):
        await self._close()
        self.c = client(self.cfg, cf.SESSION, updates=True)
        await asyncio.wait_for(self.c.connect(), 40)
        cf.SESSION.chmod(0o600)
        if await self.c.is_user_authorized():
            return await self._finish()
        while True:
            q = await self.c.qr_login()
            self.on_qr(q.url)
            try:
                await q.wait()
                return await self._finish()
            except asyncio.TimeoutError:
                continue        # codes last about 30 seconds

    def send_code(self, phone):
        async def f():
            if self.qr:
                self.qr.cancel()
            self.phone, self.sent = phone, await self.c.send_code_request(phone)
        self._go(f())

    def code(self, code):
        async def f():
            await self.c.sign_in(self.phone, code, phone_code_hash=self.sent.phone_code_hash)
            await self._finish()
        self._go(f())

    def password(self, pw):
        async def f():
            await self.c.sign_in(password=pw)
            await self._finish()
        self._go(f())

    async def _finish(self):
        cid, h, existed = await find_or_create_channel(self.c)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        old = cf.load(cf.TG, {})
        if old.get("channel") != cid:       # another account or a new channel: old index is not ours
            for p in cf.DATA.glob(cf.INDEX.name + "*"):
                p.rename(p.with_name(f"old-{secrets.token_hex(3)}-{p.name}"))
        await self._close()
        import json
        cf.write_private(cf.TG, json.dumps(dict(self.cfg, channel=cid, hash=h, token=secrets.token_urlsafe(32),
                                                port=port)))
        self.on_done(existed)

    async def _close(self):
        if self.c:
            await self.c.disconnect()
            self.c = None

    def stop(self):
        async def f():
            if self.qr:
                self.qr.cancel()
            await self._close()
            self.loop.stop()
        asyncio.run_coroutine_threadsafe(f(), self.loop)


def friendly(e):
    known = {"ApiIdInvalidError": "The API ID or hash is wrong. Copy both again from my.telegram.org.",
             "PhoneNumberInvalidError": "That phone number is not valid. Include the country code, like +91.",
             "PhoneCodeInvalidError": "That code is wrong. Try again.",
             "PhoneCodeExpiredError": "That code expired. Ask for a new one.",
             "PasswordHashInvalidError": "That password is wrong. Try again.",
             "TimeoutError": "Telegram did not answer. Check the internet connection."}
    if isinstance(e, errors.FloodWaitError):
        return f"Telegram asks you to wait {e.seconds // 60 + 1} minutes before trying again."
    return known.get(type(e).__name__, str(e) or type(e).__name__)
