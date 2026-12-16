#!/usr/bin/env python3
"""Vorhangwerk - own pictures and GIF films on Govee curtain lights (H70B...) over Wi-Fi.

    pip install pillow cryptography
    python vorhangwerk.py login                      # once, with your own Govee account
    python vorhangwerk.py devices
    python vorhangwerk.py send santa.gif --panels 3  # three spliced curtains = 90 x 32 LEDs
    python vorhangwerk.py --selftest                 # sends nothing

The curtain downloads the picture from this computer over your home network. Only a short
"fetch this address" command goes through Govee's servers. See PROTOCOL.md.

Unofficial, not affiliated with Govee. MIT licence, (c) 2026 Sprassel.
"""
import argparse
import base64
import getpass
import hashlib
import http.server
import io
import json
import os
import re
import secrets
import socket
import ssl
import struct
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import zlib
from pathlib import Path

VERSION = "1.0.0"
ACCESS = Path.home() / ".vorhangwerk.json"   # broker certificate and topics, never the password
API = "https://app2.govee.com"
APP = "7.4.10"
MAX_FRAMES = 100
MAX_BYTES = 200_000          # a 208 KB film from the Govee app plays fine, our largest own test was 103 KB
FETCH_SECONDS = 70           # the curtain retries the download for up to 60 s


class Stop(Exception):
    """Message for the user."""


# ---------------------------------------------------------------- picture -> effect bytes
def u16(*values):
    return b"".join(v.to_bytes(2, "little") for v in values)


def mirror(rows, panel):
    """Every curtain shows its columns mirrored, so each panel-wide block is flipped."""
    return [[p for i in range(0, len(row), panel) for p in reversed(row[i:i + panel])] for row in rows]


def png(rows):
    """8 bit RGB with a 4 KB zlib window, like the pictures in Govee's own scenes."""
    def chunk(kind, data):
        return len(data).to_bytes(4, "big") + kind + data + zlib.crc32(kind + data).to_bytes(4, "big")
    raw = b"".join(b"\0" + bytes(v for p in row for v in p) for row in rows)
    z = zlib.compressobj(1, zlib.DEFLATED, 12)
    size = len(rows[0]).to_bytes(4, "big") + len(rows).to_bytes(4, "big")
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", size + bytes([8, 2, 0, 0, 0]))
            + chunk(b"IDAT", z.compress(raw) + z.flush()) + chunk(b"IEND", b""))


def still_effect(rows):
    """50 5E: scene header, number of layers, one PNG layer, end."""
    data, tail = png(rows), bytes([0, 0, 0x64, 1, 0x64, 0, 0, 0])
    return (bytes([0x50, 0x5E, 1, 1, 1, 0x64, 0, 0, 1])
            + u16(3 + len(data) + len(tail)) + b"\0" + u16(len(data)) + data + tail + b"\0")


def lzw(values, bits):
    clear, end = 1 << bits, (1 << bits) + 1
    out, buffer, filled = bytearray(), 0, 0
    width, table, following, word = bits + 1, {(i,): i for i in range(clear)}, end + 1, ()

    def put(code):
        nonlocal buffer, filled
        buffer |= code << filled
        filled += width
        while filled >= 8:
            out.append(buffer & 255)
            buffer >>= 8
            filled -= 8
    put(clear)
    for v in values:
        if word + (v,) in table:
            word += (v,)
            continue
        put(table[word])
        if following < 4096:
            table[word + (v,)] = following
            if following == 1 << width:
                width += 1
            following += 1
        else:
            put(clear)
            table, following, width = {(i,): i for i in range(clear)}, end + 1, bits + 1
        word = (v,)
    put(table[word])
    put(end)
    if filled:
        out.append(buffer & 255)
    return bytes(out)


def gif(frames, times):
    """GIF89a with one global palette that loops forever; later frames only carry the changed rectangle."""
    palette = {}
    for rows in frames:
        for row in rows:
            for p in row:
                palette.setdefault(p, len(palette))
    if len(palette) > 256:
        raise Stop("Too many colours for a GIF")
    bits = max(2, (len(palette) - 1).bit_length())
    height, width = len(frames[0]), len(frames[0][0])
    out = bytearray(b"GIF89a" + u16(width, height) + bytes([0x80 | (bits - 1), 0, 0]))
    out += b"".join(bytes(p) for p in palette).ljust(3 * 2 ** bits, b"\0")
    out += b"\x21\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00"
    before = None
    for rows, ms in zip(frames, times):
        now = [[palette[p] for p in row] for row in rows]
        x0, y0, x1, y1 = 0, 0, width, height
        if before:
            changed = [(x, y) for y in range(height) for x in range(width) if now[y][x] != before[y][x]] or [(0, 0)]
            xs, ys = [x for x, _ in changed], [y for _, y in changed]
            x0, y0, x1, y1 = min(xs), min(ys), max(xs) + 1, max(ys) + 1
        data = lzw([v for row in now[y0:y1] for v in row[x0:x1]], bits)
        out += b"\x21\xf9\x04\x04" + u16(max(2, round(ms / 10))) + b"\0\0"
        out += b"\x2c" + u16(x0, y0, x1 - x0, y1 - y0) + b"\0" + bytes([bits])
        for i in range(0, len(data), 255):
            out += bytes([len(data[i:i + 255])]) + data[i:i + 255]
        out += b"\0"
        before = now
    return bytes(out) + b"\x3b"


def film_effect(frames, times):
    """50 5D: a plain GIF. Too long or too big: drop frames evenly, the total time stays the same."""
    n = min(len(frames), MAX_FRAMES)
    while n > 1:
        cut = [i * len(frames) // n for i in range(n + 1)]
        effect = b"\x50\x5d" + gif([frames[a] for a in cut[:-1]], [sum(times[a:b]) for a, b in zip(cut, cut[1:])])
        if len(effect) <= MAX_BYTES:
            return effect, n
        n = max(1, min(n - 1, n * MAX_BYTES // len(effect)))
    return still_effect(frames[0]), 1


def load(path, width, height, fit):
    """Picture or animation -> (frames as rows of (r, g, b), milliseconds per frame)."""
    from PIL import Image, ImageSequence
    frames, times = [], []
    with Image.open(path) as source:
        for picture in ImageSequence.Iterator(source):
            times.append(max(20, min(10000, int(picture.info.get("duration") or 100))))
            picture = picture.convert("RGBA")
            if picture.size != (width, height):
                scale = (min if fit == "contain" else max)(width / picture.width, height / picture.height)
                size = max(1, round(picture.width * scale)), max(1, round(picture.height * scale))
                picture = picture.resize(size, Image.Resampling.LANCZOS)
            canvas = Image.new("RGBA", (width, height), (0, 0, 0, 255))
            canvas.alpha_composite(picture.crop((max(0, (picture.width - width) // 2), max(0, (picture.height - height) // 2),
                                                 max(0, (picture.width - width) // 2) + min(width, picture.width),
                                                 max(0, (picture.height - height) // 2) + min(height, picture.height))),
                                   (max(0, (width - picture.width) // 2), max(0, (height - picture.height) // 2)))
            frames.append(canvas.convert("RGB"))
            if len(frames) >= 1000:
                break
    if len(frames) > 1:   # a GIF film has one palette for all frames
        strip = Image.new("RGB", (width, height * len(frames)))
        for i, f in enumerate(frames):
            strip.paste(f, (0, i * height))
        if strip.getcolors(256) is None:
            strip = strip.quantize(256, dither=Image.Dither.NONE).convert("RGB")
        frames = [strip.crop((0, i * height, width, (i + 1) * height)) for i in range(len(frames))]
    result = []
    for f in frames:
        data = f.tobytes()
        result.append([[tuple(data[(y * width + x) * 3:][:3]) for x in range(width)] for y in range(height)])
    return result, times


def build(path, width, height, panel, fit):
    frames, times = load(path, width, height, fit)
    if panel:
        frames = [mirror(f, panel) for f in frames]
    return (still_effect(frames[0]), 1) if len(frames) == 1 else film_effect(frames, times)


# ---------------------------------------------------------------- Govee account (unofficial app interface)
def call(method, path, client, token="", data=None):
    head = {"appVersion": APP, "clientId": client, "clientType": "1", "iotVersion": "0", "timestamp": str(int(time.time() * 1000)),
            "User-Agent": f"GoveeHome/{APP} (com.ihoment.GoVeeSensor; build:2; iOS 18.4.0) Alamofire/5.10.2", "Content-Type": "application/json"}
    if token:
        head["Authorization"] = "Bearer " + token
    request = urllib.request.Request(API + path, method=method, headers=head, data=None if data is None else json.dumps(data).encode())
    try:
        try:
            with urllib.request.urlopen(request, timeout=20) as r:
                answer = json.load(r)
        except urllib.error.HTTPError as e:
            answer = json.load(e)
    except (OSError, ValueError) as e:
        raise Stop(f"Govee does not answer properly ({type(e).__name__})") from None
    if not isinstance(answer, dict):
        raise Stop("Unexpected answer from Govee")
    return answer


def login():
    email = input("Govee e-mail: ").strip()
    password = getpass.getpass("Govee password (not stored): ")
    client = uuid.uuid5(uuid.NAMESPACE_DNS, "vorhangwerk:" + email.lower()).hex   # stable, so Govee recognises this client
    data = {"email": email, "password": password, "client": client}
    answer = call("POST", "/account/rest/account/v2/login", client, data=data)
    if str(answer.get("status")) == "454":   # new client: Govee wants a code from an e-mail
        call("POST", "/account/rest/account/v1/verification", client, data={"type": 8, "email": email})
        answer = call("POST", "/account/rest/account/v2/login", client, data={**data, "code": input("Code from Govee's e-mail: ").strip()})
    account = answer.get("client")
    if not isinstance(account, dict) or not account.get("token"):
        raise Stop(f"Login refused: {str(answer.get('message') or 'no reason given')[:120]}")
    token = account["token"]
    try:
        key = call("GET", "/app/v1/account/iot/key", client, token).get("data") or {}
        if not key.get("p12"):
            raise Stop("Govee gives no access to the message broker")
        curtains = []
        devices = call("GET", "/bff-app/v1/device/list", client, token)
        for d in (devices.get("data") or {}).get("devices") or devices.get("devices") or []:
            settings = (d.get("deviceExt") or {}).get("deviceSettings") or {}
            settings = json.loads(settings) if isinstance(settings, str) else settings
            if str(d.get("sku") or "").upper().startswith("H70B") and settings.get("topic"):
                curtains.append({"name": d.get("deviceName") or d["sku"], "sku": d["sku"], "topic": settings["topic"]})
    finally:
        call("POST", "/account/rest/account/v1/logout", client, token, {})   # the certificate keeps working
    access = {"endpoint": key["endpoint"], "p12": key["p12"], "p12Pass": key.get("p12Pass") or "", "topic": account["topic"],
              "client": f"AP/{account.get('accountId')}/a_{client}", "curtains": curtains}
    fd = os.open(ACCESS, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(access, f)
    print(f"Ready. Access stored in {ACCESS} - treat this file like a password.")
    return access


def stored():
    try:
        return json.loads(ACCESS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Stop("Please run 'python vorhangwerk.py login' first") from None


# ---------------------------------------------------------------- minimal MQTT 3.1.1 client
def text(s):
    b = s.encode()
    return struct.pack(">H", len(b)) + b


def packet(head, body=b""):
    n, length = len(body), bytearray()
    while True:
        n, b = n >> 7, n & 127
        length.append(b | (128 if n else 0))
        if not n:
            return bytes([head]) + bytes(length) + body


def take(buffer):
    """Remove complete packets from the buffer -> [(head, body)]"""
    out = []
    while len(buffer) >= 2:
        n, shift, i = 0, 0, 1
        while True:
            if i >= len(buffer):
                return out
            n |= (buffer[i] & 127) << shift
            shift, i = shift + 7, i + 1
            if not buffer[i - 1] & 128:
                break
            if shift > 21:
                raise ConnectionError("unreadable")
        if len(buffer) < i + n:
            return out
        out.append((buffer[0], bytes(buffer[i:i + n])))
        del buffer[:i + n]
    return out


def tls(access):
    from cryptography.hazmat.primitives.serialization import BestAvailableEncryption, Encoding, PrivateFormat, pkcs12
    key, cert, more = pkcs12.load_key_and_certificates(base64.b64decode(access["p12"]), access["p12Pass"].encode())
    context, password = ssl.create_default_context(), uuid.uuid4().hex
    fd, path = tempfile.mkstemp(prefix="vw_")   # Python can only load certificates from a file
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, BestAvailableEncryption(password.encode()))
                    + cert.public_bytes(Encoding.PEM) + b"".join(c.public_bytes(Encoding.PEM) for c in more or []))
        context.load_cert_chain(path, password=password)
    finally:
        os.remove(path)
    return context


class Broker:
    def __init__(self, access):
        host = access["endpoint"]
        if not re.fullmatch(r"[a-z0-9.-]+\.amazonaws\.com", host or ""):
            raise Stop("Unexpected broker address")
        self.socket = tls(access).wrap_socket(socket.create_connection((host, 8883), 15), server_hostname=host)
        self.buffer, self.alive, self.mail = bytearray(), time.time(), []
        self.socket.sendall(packet(0x10, text("MQTT") + bytes([4, 2]) + struct.pack(">H", 60) + text(access["client"])))
        if self.wait(0x20)[1:2] != b"\0":
            raise ConnectionError("refused")
        self.socket.sendall(packet(0x82, struct.pack(">H", 1) + text(access["topic"]) + b"\0"))
        self.wait(0x90)

    def read(self):
        self.socket.settimeout(2)
        if time.time() - self.alive > 30:
            self.socket.sendall(packet(0xC0))
            self.alive = time.time()
        try:
            data = self.socket.recv(65536)
        except (TimeoutError, socket.timeout, ssl.SSLWantReadError):
            return []
        if not data:
            raise ConnectionError("closed")
        self.buffer += data
        return take(self.buffer)

    def wait(self, kind):
        end = time.time() + 15
        while time.time() < end:
            answer = None
            for head, body in self.read():
                if head & 0xF0 == 0x30:
                    self.mail.append((head, body))
                elif head & 0xF0 == kind:
                    answer = body
            if answer is not None:
                return answer
        raise ConnectionError("no answer")

    def publish(self, topic, message):
        self.socket.sendall(packet(0x32, text(topic) + struct.pack(">H", 77) + message))
        self.wait(0x40)

    def messages(self):
        mail, self.mail = self.mail, []
        for head, body in mail + [m for m in self.read() if m[0] & 0xF0 == 0x30]:
            n = struct.unpack(">H", body[:2])[0]
            yield body[2 + n + (2 if head & 6 else 0):]

    def close(self):
        try:
            self.socket.sendall(packet(0xE0))
            self.socket.close()
        except OSError:
            pass


# ---------------------------------------------------------------- the command
def pt_url(url, account_topic, transaction):
    show = bytes([0x33, 0x05, 0x0A, 0xFE, 0]).ljust(19, b"\0")
    xor = 0
    for b in show:
        xor ^= b
    head = bytes.fromhex("fc01053c00010158")   # 3c00 = 60 s to download, 58 = picture or GIF
    value = [base64.b64encode(x).decode() for x in (head, url.encode(), show + bytes([xor]))]
    return json.dumps({"msg": {"accountTopic": account_topic, "cmd": "ptUrl", "cmdVersion": 0, "data": {"value": value, "write": True},
                               "origin": 32, "transaction": transaction, "type": 1}}, separators=(",", ":")).encode()


def result(message, transaction):
    """True = shown, False = refused, None = not an answer to this command."""
    try:
        j = json.loads(message)
        if j.get("cmd") != "ptUrl" or j.get("transaction") != transaction:
            return None
        b = base64.b64decode(j["op"]["command"][0])
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return None
    return b[2] == 0 if b[:2] == b"\x33\x05" and len(b) > 2 else None


def serve(effect, host, port=0):
    """Offer exactly one file under a random name -> (server, address, list that counts the downloads)."""
    path, etag, seen = f"/{secrets.token_hex(16)}", hashlib.md5(effect).hexdigest(), []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.split("?")[0] != path:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(effect)))
            self.send_header("ETag", f'"{etag}"')
            self.end_headers()
            if self.command == "GET":
                self.wfile.write(effect)
                seen.append(self.client_address[0])
        do_HEAD = do_GET

        def log_message(self, *args):
            pass
    server = http.server.ThreadingHTTPServer((host, port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://{host}:{server.server_port}{path}?id=1&type=3&md5={etag}", seen


def own_address():
    """Address of this computer in the home network (nothing is sent)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))
        return s.getsockname()[0]


def send(access, curtain, effect, host, port=0):
    server, url, seen = serve(effect, host, port)
    broker = None
    try:
        broker = Broker(access)
        transaction = f"u_{int(time.time() * 1000)}000"
        broker.publish(curtain["topic"], pt_url(url, access["topic"], transaction))
        print("Command sent, the curtain downloads the picture ...")
        end = time.time() + FETCH_SECONDS
        while time.time() < end:
            for message in broker.messages():
                ok = result(message, transaction)
                if ok:
                    return
                if ok is False:
                    raise Stop("The curtain could not use the picture" + ("" if seen else " - it never reached this computer, see 'Trouble' in the README"))
        raise Stop("No answer from the curtain" + ("" if seen else " and no download - see 'Trouble' in the README"))
    except (ConnectionError, ssl.SSLError):
        raise Stop("Govee's message broker refused the connection. Try 'login' again") from None
    except OSError as e:
        raise Stop(f"Network problem ({type(e).__name__})") from None
    finally:
        if broker:
            broker.close()
        server.shutdown()
        server.server_close()


def choose(access, wanted):
    curtains = access["curtains"]
    if wanted:
        curtains = [c for c in curtains if wanted.lower() in c["name"].lower()]
    if len(curtains) != 1:
        raise Stop("Please pick one curtain with --device: " + (", ".join(c["name"] for c in access["curtains"]) or "none found in this account"))
    return curtains[0]


# ---------------------------------------------------------------- self test: builds everything, sends nothing
def pixels(image):
    data = image.convert("RGB").tobytes()
    return [tuple(data[i:i + 3]) for i in range(0, len(data), 3)]


def selftest():
    from PIL import Image
    black, red, green = (0, 0, 0), (255, 0, 0), (0, 255, 0)
    rows = [[red if (x, y) == (0, 0) else green if (x, y) == (89, 31) else black for x in range(90)] for y in range(32)]
    assert mirror(mirror(rows, 30), 30) == rows and mirror(rows, 30)[0][29] == red
    effect = still_effect(rows)
    size = int.from_bytes(effect[12:14], "little")
    picture = Image.open(io.BytesIO(effect[14:14 + size])).convert("RGB")
    assert effect[:2] == b"\x50\x5e" and picture.size == (90, 32) and picture.getpixel((0, 0)) == red and picture.getpixel((89, 31)) == green
    frames = [[[(i * 2, (x * y) % 256 // 32 * 32, 255 if x == i else 0) for x in range(90)] for y in range(32)] for i in range(12)]
    strip = Image.new("RGB", (90, 32 * 12))
    strip.putdata([p for f in frames for row in f for p in row])
    strip = strip.quantize(256, dither=Image.Dither.NONE).convert("RGB")
    data = pixels(strip)
    frames = [[data[(i * 32 + y) * 90:][:90] for y in range(32)] for i in range(12)]
    effect, n = film_effect(frames, [100] * 11 + [700])
    film = Image.open(io.BytesIO(effect[2:]))
    assert effect[:8] == b"\x50\x5dGIF89a" and n == film.n_frames == 12
    for i, f in enumerate(frames):
        film.seek(i)
        assert pixels(film) == [p for row in f for p in row] and film.info["duration"] == (700 if i == 11 else 100)
    value = json.loads(pt_url("http://192.0.2.5/x", "T", "u_1"))["msg"]["data"]["value"]
    assert value[0] == "/AEFPAABAVg=" and base64.b64decode(value[2]).hex() == "33050afe" + "00" * 15 + "c2"
    buffer = bytearray(packet(0x30, text("T") + b"x" * 300) + packet(0xD0) + b"\x30")
    assert [h for h, _ in take(buffer)] == [0x30, 0xD0] and buffer == b"\x30"
    server, url, seen = serve(effect, "127.0.0.1")
    with urllib.request.urlopen(url) as r:
        assert r.read() == effect and hashlib.md5(effect).hexdigest() in r.headers["ETag"]
    server.shutdown()
    server.server_close()
    assert seen == ["127.0.0.1"]
    print("Self test OK - nothing was sent to a lamp or to Govee.")


def main():
    p = argparse.ArgumentParser(description="Own pictures and GIF films on Govee curtain lights over Wi-Fi.")
    p.add_argument("--selftest", action="store_true", help="check the encoders, sends nothing")
    p.add_argument("--version", action="version", version=VERSION)
    sub = p.add_subparsers(dest="command")
    sub.add_parser("login", help="log in once with your Govee account")
    sub.add_parser("devices", help="curtains found at login")
    sub.add_parser("forget", help="delete the stored access")
    s = sub.add_parser("send", help="show a picture or an animated GIF")
    s.add_argument("file")
    s.add_argument("--device", help="(part of) the curtain's name")
    s.add_argument("--panels", type=int, default=1, help="number of spliced curtains (default 1)")
    s.add_argument("--panel", default="30x32", help="LEDs of one curtain, default 30x32 (H70B6)")
    s.add_argument("--no-mirror", action="store_true", help="if the picture appears mirrored on your model")
    s.add_argument("--fit", choices=("contain", "cover"), default="contain")
    s.add_argument("--host", help="address of this computer in the home network")
    s.add_argument("--port", type=int, default=0, help="fixed port, e.g. for a firewall rule")
    s.add_argument("--save", metavar="FILE", help="only write the effect bytes to a file, send nothing")
    a = p.parse_args()
    if a.selftest:
        return selftest()
    if a.command == "login":
        a.command, _ = "devices", login()
    if a.command == "devices":
        for c in stored()["curtains"] or [{"name": "No curtain (H70B...) in this account", "sku": "-"}]:
            print(f"{c['name']} ({c['sku']})")
    elif a.command == "forget":
        ACCESS.unlink(missing_ok=True)
        print("Access deleted from this computer.")
    elif a.command == "send":
        size = re.fullmatch(r"(\d{1,3})x(\d{1,3})", a.panel)
        if not size or not 1 <= a.panels <= 8 or 0 in map(int, size.groups()):
            raise Stop("--panel looks like 30x32, --panels is 1 to 8")
        width, height = map(int, size.groups())
        try:
            effect, n = build(a.file, width * a.panels, height, 0 if a.no_mirror else width, a.fit)
        except (OSError, ValueError) as e:
            raise Stop(f"Cannot read this picture ({type(e).__name__})") from None
        print(f"{n} picture{'s' if n > 1 else ''}, {len(effect)} bytes")
        if a.save:
            Path(a.save).write_bytes(effect)
            return None
        access = stored()
        send(access, choose(access, a.device), effect, a.host or own_address(), a.port)
        print("On the curtain.")
    else:
        p.print_help()
    return None


if __name__ == "__main__":
    try:
        main()
    except Stop as e:
        sys.exit(f"{e}")
    except KeyboardInterrupt:
        sys.exit("Stopped")
