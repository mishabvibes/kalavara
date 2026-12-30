"""Small WebDAV server on 127.0.0.1 so rclone can mount the Telegram store."""
import email.utils
import hmac
import logging
import posixpath
import re
import time
from urllib.parse import quote, unquote, urlsplit
from xml.sax.saxutils import escape

from aiohttp import web

from .index import norm
from .store import Short

log = logging.getLogger("kalavara.dav")
TOTAL = 100 * 1024 ** 4     # what `df` shows; Telegram states no total


def make_app(store, token):
    ix = store.ix

    @web.middleware
    async def auth(req, handler):
        if not hmac.compare_digest(req.headers.get("Authorization", ""), "Bearer " + token):
            return web.Response(status=401)
        return await handler(req)

    def where(req):
        return norm(unquote(req.rel_url.raw_path))

    def entry(n):
        href = quote(n["path"]) + ("/" if n["dir"] and n["path"] != "/" else "")
        kind = "<d:resourcetype><d:collection/></d:resourcetype>" if n["dir"] else \
            f"<d:resourcetype/><d:getcontentlength>{n['size']}</d:getcontentlength>"
        quota = ""
        if n["path"] == "/":
            u = ix.used()
            quota = f"<d:quota-used-bytes>{u}</d:quota-used-bytes>" \
                    f"<d:quota-available-bytes>{max(0, TOTAL - u)}</d:quota-available-bytes>"
        return (f"<d:response><d:href>{escape(href)}</d:href><d:propstat><d:prop>{kind}{quota}"
                f"<d:getlastmodified>{email.utils.formatdate(n['mtime'], usegmt=True)}</d:getlastmodified>"
                "</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>")

    async def propfind(req):
        n = ix.get(where(req))
        if not n:
            return web.Response(status=404)
        rows = [n]
        if n["dir"] and req.headers.get("Depth", "1") != "0":
            rows += ix.children(n["path"])
        xml = '<?xml version="1.0" encoding="utf-8"?><d:multistatus xmlns:d="DAV:">' + \
            "".join(map(entry, rows)) + "</d:multistatus>"
        return web.Response(status=207, text=xml, content_type="application/xml")

    async def get(req):
        n = ix.get(where(req))
        if not n or n["dir"]:
            return web.Response(status=404)
        size, start, end, status = n["size"], 0, n["size"], 200
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", req.headers.get("Range", ""))
        if m and (m[1] or m[2]):
            if m[1]:
                start, end = int(m[1]), min(size, int(m[2]) + 1 if m[2] else size)
            else:
                start = max(0, size - int(m[2]))
            if start >= size or end <= start:
                return web.Response(status=416, headers={"Content-Range": f"bytes */{size}"})
            status = 206
        h = {"Accept-Ranges": "bytes", "Content-Length": str(end - start),
             "Content-Type": "application/octet-stream",
             "Last-Modified": email.utils.formatdate(n["mtime"], usegmt=True)}
        if status == 206:
            h["Content-Range"] = f"bytes {start}-{end - 1}/{size}"
        res = web.StreamResponse(status=status, headers=h)
        extents = ix.extents(n["path"])
        try:
            await res.prepare(req)
            if req.method != "HEAD":
                async for c in store.read(extents, start, end - start):
                    await res.write(c)
            await res.write_eof()
        except ConnectionResetError:
            pass            # rclone jumped elsewhere in the file; normal
        return res

    async def put(req):
        path = where(req)
        old = ix.get(path)
        if path == "/" or (old and old["dir"]):
            return web.Response(status=405)
        parent = ix.get(posixpath.dirname(path))
        if not parent or not parent["dir"]:
            return web.Response(status=409)
        size = req.content_length
        mtime = int(float(req.headers.get("X-OC-Mtime") or time.time()))
        body = req.content.iter_chunked(256 * 1024)
        if size is None:            # only when a program streams with no known length
            import tempfile
            tmp = tempfile.TemporaryFile(dir=posixpath.dirname(ix.file))
            async for c in body:
                tmp.write(c)
            size = tmp.tell()
            tmp.seek(0)

            async def replay():
                while c := tmp.read(256 * 1024):
                    yield c
            body = replay()
        try:
            await store.write(path, size, mtime, body)
        except Short:
            return web.Response(status=400, text="incomplete upload")
        return web.Response(status=204 if old else 201, headers={"X-OC-Mtime": "accepted"})

    async def mkcol(req):
        path = where(req)
        if ix.get(path):
            return web.Response(status=405)
        parent = ix.get(posixpath.dirname(path))
        if not parent or not parent["dir"]:
            return web.Response(status=409)
        ix.mkdir(path)
        return web.Response(status=201)

    async def delete(req):
        path = where(req)
        if path == "/":
            return web.Response(status=403)
        if not ix.get(path):
            return web.Response(status=404)
        ix.delete(path)
        return web.Response(status=204)

    async def move_copy(req):
        src = where(req)
        dst = norm(unquote(urlsplit(req.headers.get("Destination", "")).path))
        if not ix.get(src):
            return web.Response(status=404)
        if "/" in (src, dst) or src == dst or (dst + "/").startswith(src + "/") or (src + "/").startswith(dst + "/"):
            return web.Response(status=403)
        parent = ix.get(posixpath.dirname(dst))
        if not parent or not parent["dir"]:
            return web.Response(status=409)
        had = ix.get(dst)
        if had and req.headers.get("Overwrite", "T") == "F":
            return web.Response(status=412)
        (ix.move if req.method == "MOVE" else ix.copy)(src, dst)
        return web.Response(status=204 if had else 201)

    async def options(req):
        return web.Response(headers={"DAV": "1", "Allow": "OPTIONS,PROPFIND,GET,HEAD,PUT,MKCOL,DELETE,MOVE,COPY"})

    table = dict(PROPFIND=propfind, GET=get, HEAD=get, PUT=put, MKCOL=mkcol, DELETE=delete,
                 MOVE=move_copy, COPY=move_copy, OPTIONS=options)

    async def route(req):
        h = table.get(req.method)
        return await h(req) if h else web.Response(status=405)

    app = web.Application(middlewares=[auth])
    app.router.add_route("*", "/{p:.*}", route)
    return app
