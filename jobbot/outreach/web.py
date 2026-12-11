"""Polite page fetching for outreach: robots.txt is honoured, hosts are rate limited, private addresses are refused
(the URLs come from search results). Never prints or logs a URL or an exception text."""
import contextlib
import html
import ipaddress
import re
import socket
import threading
import time
from urllib.parse import urljoin, urlparse

import requests
import urllib3

UA = "Mozilla/5.0 (compatible; job-autofinder personal bot)"
HOST_DELAY = 2.0          # seconds between requests to one host
MAX_BYTES = 600_000


MAX_RULES, MAX_PATTERN, MAX_PATH = 200, 100, 1000   # robots.txt comes from the remote site: bound the work it can cause


def _glob(pattern: str, text: str) -> bool:
    """Whole-string match where * matches any run of characters, in O(len(pattern) * len(text)); no regex, so no backtracking blow-up."""
    p = t = star = mark = 0
    star = -1
    while t < len(text):
        if p < len(pattern) and pattern[p] == "*":
            star, mark = p, t
            p += 1
        elif p < len(pattern) and pattern[p] == text[t]:
            p += 1
            t += 1
        elif star != -1:
            p, mark = star + 1, mark + 1
            t = mark
        else:
            return False
    while p < len(pattern) and pattern[p] == "*":
        p += 1
    return p == len(pattern)


class Robots:
    """robots.txt rules for our user agent, with the * and $ wildcards; the longest matching rule wins, Allow wins a tie.
    (urllib.robotparser reads "Disallow: /?" as "Disallow: /" and would close whole sites.)
    A file with more rules or longer patterns than the caps is treated as "everything disallowed"."""

    def __init__(self, text: str):
        groups: list[tuple[list[str], list[tuple[bool, str]]]] = []
        last_was_agent = False
        for line in text.splitlines():
            line = line.split("#")[0].strip()
            if ":" not in line:
                continue
            field, value = (s.strip() for s in line.split(":", 1))
            field = field.lower()
            if field == "user-agent":
                if not last_was_agent:
                    groups.append(([], []))
                groups[-1][0].append(value.lower())
                last_was_agent = True
                continue
            last_was_agent = False
            if field in ("allow", "disallow") and groups:
                groups[-1][1].append((field == "allow", value))
        ours = next((rules for agents, rules in groups if any(a != "*" and a in UA.lower() for a in agents)), None)
        if ours is None:
            ours = next((rules for agents, rules in groups if "*" in agents), [])
        ours = [(allow, path) for allow, path in ours if path]  # an empty Disallow allows everything
        self.deny_all = len(ours) > MAX_RULES or any(len(path) > MAX_PATTERN for _, path in ours)
        self.rules = [(allow, path[:-1] if path.endswith("$") else path, path.endswith("$"), len(path)) for allow, path in ours]

    def allows(self, path_and_query: str) -> bool:
        if self.deny_all or len(path_and_query) > MAX_PATH:
            return False
        best = None
        for allow, pattern, anchored, size in self.rules:
            if _glob(pattern if anchored else pattern + "*", path_and_query) and (best is None or size > best[0] or (size == best[0] and allow)):
                best = (size, allow)
        return True if best is None else best[1]


_robots: dict[str, Robots | None] = {}
_last_hit: dict[str, float] = {}

EMAIL = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}")  # bounded: an unbounded run on a page of one long word is quadratic
TME = re.compile(r"(?:https?://)?(?:t|telegram)\.me/([A-Za-z0-9_]{5,32})(?![A-Za-z0-9_/])", re.I)
WA = re.compile(r"(?:wa\.me/|whatsapp\.com/send/?\?(?:[^\"'\s<>]*?&(?:amp;)?)?phone=|whatsapp://send/?\?phone=)\+?(\d{10,15})", re.I)
SKIP_EMAIL = ("example.", "sentry", "wixpress", "@2x", ".png", ".jpg", ".svg", "noreply", "no-reply",
              "ivanov@", "ivan@", "petrov@", "name@", "email@", "your@", "user@", "test@", "mail@mail.", "@domain.", "@site.")  # placeholders from web templates


def host(url: str) -> str:
    return urlparse(url).netloc.lower().split(":")[0].removeprefix("www.")


NAT64 = ipaddress.ip_network("64:ff9b::/96")


def _is_public_ip(ip: str) -> bool:
    """A globally routable address. IPv6 forms that carry an IPv4 address (mapped, 6to4, Teredo, NAT64) must carry a public one."""
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    if isinstance(a, ipaddress.IPv6Address):
        embedded = [a.ipv4_mapped, a.sixtofour, a.teredo[1] if a.teredo else None]
        if a in NAT64:
            embedded.append(ipaddress.IPv4Address(int(a) & 0xFFFFFFFF))
        if any(e is not None and not e.is_global for e in embedded):
            return False
    return a.is_global


_guard = threading.local()
_real_getaddrinfo = socket.getaddrinfo


def _guarded_getaddrinfo(host, port, *args, **kwargs):
    """While a guarded request runs in this thread, name resolution drops every non-public address. The connection is made
    to the addresses of this very answer, so the name cannot be re-resolved to a private address between check and connect
    (DNS rebinding). Outside guarded requests (Telegram, the LLM, the search API) it behaves exactly like socket.getaddrinfo."""
    infos = _real_getaddrinfo(host, port, *args, **kwargs)
    if not getattr(_guard, "on", False):
        return infos
    public = [i for i in infos if _is_public_ip(i[4][0])]
    if not public:
        raise socket.gaierror("no public address")
    return public


socket.getaddrinfo = _guarded_getaddrinfo  # urllib3 looks the function up at call time, so the patch takes effect


@contextlib.contextmanager
def _guarded():
    _guard.on = True
    try:
        yield
    finally:
        _guard.on = False


def _public(hostname: str) -> bool:
    try:
        infos = socket.getaddrinfo(hostname, None)
    except OSError:
        return False
    return all(_is_public_ip(i[4][0]) for i in infos)


MAX_REDIRECTS = 5
WEB_PORTS = (None, 80, 443)  # pages are fetched only from ordinary web ports
READ_SECONDS = 30


def _read(r) -> bytes | None:
    """The body, at most MAX_BYTES, within READ_SECONDS in total: a server dripping one byte at a time (the socket timeout
    restarts on every byte) cannot hold the pass for ever. None when the deadline passes."""
    deadline, chunks, size = time.time() + READ_SECONDS, [], 0
    while size < MAX_BYTES:
        if time.time() > deadline:
            return None
        chunk = r.raw.read(min(16384, MAX_BYTES - size), decode_content=True)
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
    return b"".join(chunks)


def _peer_is_public(r) -> bool:
    """The address the socket really connected to must be public too: the name was checked before connecting, but a DNS
    answer can change in between (rebinding). The GET itself has already gone out, but nothing of the answer is read.
    When the socket cannot be inspected the check is skipped, the name check above still applies."""
    sock = getattr(getattr(r.raw, "connection", None), "sock", None)
    if sock is None:
        return True
    try:
        return _is_public_ip(sock.getpeername()[0])
    except (OSError, IndexError):
        return False


def _open(url: str, check_robots: bool):
    """GET with redirects followed by hand: every hop must be http(s) to a public address (a public site must not be able to
    send the bot to 127.0.0.1 or a cloud metadata address) and, for pages, allowed by that host's robots.txt.
    Returns an open streaming response, or None. The caller closes it."""
    for _ in range(MAX_REDIRECTS + 1):
        p = urlparse(url)
        try:
            port = p.port
        except ValueError:
            return None
        if p.scheme not in ("http", "https") or not p.hostname or port not in WEB_PORTS or not _public(p.hostname):
            return None  # only ports 80 and 443: any other port on a public name may be a service of this very server
        if check_robots:
            if not _allowed(url):
                return None
            wait = HOST_DELAY - (time.time() - _last_hit.get(p.netloc, 0))
            if wait > 0:
                time.sleep(wait)
            _last_hit[p.netloc] = time.time()
        try:
            with _guarded():  # no proxy from the environment either: the guard must see the real destination
                r = requests.get(url, headers={"User-Agent": UA, "Accept-Language": "ru,en;q=0.8"}, timeout=(10, 10), stream=True,
                                 allow_redirects=False, proxies={"http": None, "https": None})
        except requests.RequestException:
            return None
        if not _peer_is_public(r):
            r.close()
            return None
        if r.is_redirect:
            location = r.headers.get("Location")
            r.close()
            if not location:
                return None
            url = urljoin(url, location)
            continue
        return r
    return None


def _allowed(url: str) -> bool:
    p = urlparse(url)
    base = f"{p.scheme}://{p.netloc}"
    if base not in _robots:
        r = _open(base + "/robots.txt", check_robots=False)
        if r is None:
            _robots[base] = None  # unreachable or refused: skip the host this run
        else:
            # 5xx: skip the host this run; 4xx: no robots.txt, everything allowed
            try:
                body = _read(r) if r.status_code < 400 else b""
                text = None if body is None else body.decode("utf-8", "replace")
            except (requests.RequestException, urllib3.exceptions.HTTPError, OSError):
                text = None
            _robots[base] = None if r.status_code >= 500 or text is None else Robots(text)
            r.close()
    rules = _robots[base]
    return rules is not None and rules.allows((p.path or "/") + ("?" + p.query if p.query else ""))


FETCH_SECONDS = 45  # the whole fetch: robots.txt, redirects, headers and body
MAX_STUCK = 5       # fetches abandoned at the deadline that still hang on a hostile server (each holds a thread and a socket)
_stuck: list[threading.Thread] = []


def saturated() -> bool:
    """True while MAX_STUCK abandoned fetches are still hanging: callers stop fetching instead of piling up threads and sockets,
    and keep what is left for a later pass (not treated as a failure of the page)."""
    _stuck[:] = [w for w in _stuck if w.is_alive()]
    return len(_stuck) >= MAX_STUCK


def fetch(url: str) -> str | None:
    """HTML of a public page, or None when it is refused, unreachable, not HTML or not done within FETCH_SECONDS in total.
    requests has no total timeout (each socket read gets its own, restarted by every byte), so a server dripping its
    headers or body would hold the pass for ever; the work runs in a daemon thread that is simply given up on."""
    box: list[str | None] = []

    def work() -> None:
        try:
            box.append(_fetch(url))
        except Exception:  # noqa: BLE001 - a fetch must never end in a traceback: it could carry the url, and the pass goes on
            box.append(None)

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    worker.join(FETCH_SECONDS)
    if worker.is_alive():
        _stuck.append(worker)
    return box[0] if box else None


def _fetch(url: str) -> str | None:
    r = _open(url, check_robots=True)
    if r is None:
        return None
    try:
        if r.status_code != 200 or "html" not in r.headers.get("content-type", "").lower():
            return None
        raw = _read(r)
        if raw is None:
            return None
    except (requests.RequestException, urllib3.exceptions.HTTPError, OSError):
        return None
    finally:
        r.close()
    declared = re.search(rb'charset=["\']?([A-Za-z0-9_-]+)', raw[:4000])
    for enc in ([declared.group(1).decode("ascii")] if declared else []) + ["utf-8", "cp1251"]:
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace")


SKIP_BODIES = ("script", "style", "noscript", "svg")
TAG_NAME = re.compile(r"/?([a-z][a-z0-9]*)")
MAX_TAG = 2000


def _scan(page: str) -> tuple[str, str]:
    """(title, visible text) in one linear pass. Tags are cut with str.find inside a bounded window and the bodies of
    script, style and the like are skipped, so a hostile page cannot make this quadratic the way tag regexes can."""
    low = page.lower()
    text: list[str] = []
    title: list[str] = []
    in_title, i, n = False, 0, len(page)
    while i < n:
        j = page.find("<", i)
        chunk = page[i:] if j == -1 else page[i:j]
        (title if in_title else text).append(chunk)
        if j == -1:
            break
        if low.startswith("<!--", j):
            end = low.find("-->", j + 4)
            if end == -1:
                break
            i = end + 3
            continue
        k = page.find(">", j, j + MAX_TAG)
        if k == -1:  # a stray "<" that opens no tag: keep it as text
            text.append(" ")
            i = j + 1
            continue
        m = TAG_NAME.match(low, j + 1, k)
        if not m and low[j + 1 : j + 2] not in ("!", "?"):  # "1 < 2": not a tag (doctype and xml declarations are)
            text.append("<")
            i = j + 1
            continue
        name, closing = (m.group(1), low[j + 1] == "/") if m else ("", False)
        if name in SKIP_BODIES and not closing:
            end = low.find("</" + name, k)
            close = low.find(">", end) if end != -1 else -1
            if close == -1:
                break  # never closed: the rest is script
            i = close + 1
            continue
        if name == "title":
            in_title = not closing
        text.append(" ")
        i = k + 1
    return " ".join(html.unescape("".join(title)).split())[:200], " ".join(html.unescape("".join(text)).split())


def title_of(page: str) -> str:
    return _scan(page)[0]


RU_HOSTS = (".ru", ".xn--p1ai", ".su")  # .ru, .рф, .su


HTML_LANG = re.compile(r"<html\b[^>]{0,500}?\blang=[\"']?([A-Za-z]{2})", re.I)
CYRILLIC = re.compile("[а-яё]", re.I)


def russian(url: str, page: str) -> bool:
    """A site for the Russian-speaking market: a Russian domain, <html lang="ru">, a title with Cyrillic in it, or at least 10%
    Cyrillic among the letters of the text. Each alone is enough: many Russian pages begin with a long run of Latin service
    text (menus, widgets), and their studio pages are full of Latin tech words (Flutter, Dart, SMM); foreign sites score 0."""
    if host(url).endswith(RU_HOSTS):
        return True
    lang = HTML_LANG.search(page[:5000])
    title, text = _scan(page)
    if (lang and lang.group(1).lower() == "ru") or CYRILLIC.search(title):
        return True
    text = text[:20000]
    cyr = sum(1 for c in text if "а" <= c <= "я" or "А" <= c <= "Я" or c in "ёЁ")
    lat = sum(1 for c in text if "a" <= c <= "z" or "A" <= c <= "Z")
    return cyr >= 0.1 * (cyr + lat) if cyr + lat else True  # no text at all (a page drawn by scripts): leave it to the LLM


def text_of(page: str, limit: int = 4000) -> str:
    return _scan(page)[1][:limit]


def links_of(page: str, base: str) -> list[str]:
    seen: dict[str, None] = {}
    for href in re.findall(r'href=["\']([^"\'#]+)', page):
        absolute = urljoin(base, html.unescape(href).strip())
        if absolute.startswith(("http://", "https://")):
            seen.setdefault(absolute, None)
    return list(seen)


def emails_of(page: str) -> list[str]:
    found = [e.lower() for e in EMAIL.findall(html.unescape(page)) if not any(s in e.lower() for s in SKIP_EMAIL)]
    return list(dict.fromkeys(found))[:5]


def whatsapp_links(page: str) -> list[str]:
    """WhatsApp contacts of a page (wa.me links, api.whatsapp.com/send?phone=...), each as https://wa.me/<digits>."""
    return list(dict.fromkeys("https://wa.me/" + n for n in WA.findall(page)))


def tme_names(page: str) -> list[str]:
    return list(dict.fromkeys(n for n in TME.findall(page) if n.lower() not in {"share", "joinchat", "addstickers", "iv"}))
