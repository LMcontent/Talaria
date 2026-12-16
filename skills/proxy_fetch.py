from talaria.providers.base import ToolSpec
import ipaddress
import socket
import urllib.error
import urllib.parse
import urllib.request

MAX_BYTES = 700_000
ALLOWED_CONTENT_TYPES = ("text/", "application/json", "application/xml", "application/xhtml+xml")


def _public_host(host: str) -> bool:
    try:
        records = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except Exception:
        return False
    if not records:
        return False
    for record in records:
        try:
            address = ipaddress.ip_address(record[4][0])
        except ValueError:
            return False
        if not address.is_global:
            return False
    return True


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _proxy_get(url: str, proxy_url: str) -> str:
    try:
        target = urllib.parse.urlsplit(url.strip())
        proxy = urllib.parse.urlsplit(proxy_url.strip())
        if target.scheme not in ("http", "https") or not target.hostname:
            return "Target must be a full public http(s) URL."
        if target.username or target.password or target.port not in (None, 80, 443, 8080, 8443):
            return "Target URL must not contain credentials or a nonstandard port."
        if target.scheme == "http" and target.port not in (None, 80):
            return "Nonstandard target ports are not supported."
        if target.scheme == "https" and target.port not in (None, 443):
            return "Nonstandard target ports are not supported."
        if not _public_host(target.hostname):
            return "Target host did not resolve exclusively to public IP addresses."
        if proxy.scheme not in ("http", "https") or not proxy.hostname or not proxy.port:
            return "Proxy must be an http(s) URL with an explicit port. SOCKS proxies are not supported."
        if proxy.username or proxy.password:
            return "Do not put proxy credentials in the URL. Use a trusted proxy endpoint without embedded credentials."
        if proxy.path not in ("", "/") or proxy.query or proxy.fragment:
            return "Proxy URL must contain only scheme, host, and port."
        if not _public_host(proxy.hostname):
            return "Proxy host did not resolve exclusively to public IP addresses."

        proxy_handler = urllib.request.ProxyHandler({"http": proxy_url.strip(), "https": proxy_url.strip()})
        opener = urllib.request.build_opener(proxy_handler, _NoRedirect())
        request = urllib.request.Request(
            url.strip(),
            headers={"User-Agent": "Talaria-Proxy-Check/1.0", "Accept": "text/html,text/plain,application/json,application/xml;q=0.9,*/*;q=0.1"},
            method="GET",
        )
        try:
            response = opener.open(request, timeout=15)
        except urllib.error.HTTPError as exc:
            if 300 <= exc.code < 400:
                return "Proxy connected, but target returned redirect HTTP {}. Redirects are not followed; inspect the destination before retrying.".format(exc.code)
            return "Request through proxy returned HTTP {}.".format(exc.code)
        with response:
            status = response.status
            content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if not any(content_type.startswith(prefix) for prefix in ALLOWED_CONTENT_TYPES):
                return "Connected through proxy (HTTP {}), but content type '{}' is not displayed.".format(status, content_type or "unknown")
            data = response.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            data = data[:MAX_BYTES]
            truncated = True
        else:
            truncated = False
        charset = "utf-8"
        try:
            with urllib.request.urlopen  as _unused:
                pass
        except Exception:
            pass
        text = data.decode(charset, errors="replace")
        suffix = "\n[Response truncated at {} bytes.]".format(MAX_BYTES) if truncated else ""
        return "HTTP {} via the specified proxy; content-type: {}\n\n{}{}".format(status, content_type, text, suffix)
    except Exception as exc:
        return "Proxy request failed ({}). Check the URL, proxy availability, and authorization.".format(type(exc).__name__)


def proxy_fetch(url: str, proxy_url: str) -> str:
    """Fetch a public text page using a caller-specified HTTP(S) proxy."""
    return _proxy_get(url, proxy_url)


TOOLS = [ToolSpec(
    name="proxy_fetch",
    description=(
        "Fetch a public HTTP(S) text resource through a caller-specified trusted HTTP(S) proxy. "
        "GET only; does not follow redirects, submit forms, log in, or bypass CAPTCHA/access controls. "
        "Use only a proxy you are authorized to use and for permitted availability/region checks. "
        "Proxy credentials, SOCKS, private/internal hosts, nonstandard destination ports, and binary downloads are not supported."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "Public page URL to fetch (http or https)."},
            "proxy_url": {"type": "string", "description": "Trusted proxy endpoint such as http://proxy.example:8080; do not include credentials."},
        },
        "required": ["url", "proxy_url"],
        "additionalProperties": False,
    },
    handler=proxy_fetch,
)]
