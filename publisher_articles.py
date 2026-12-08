"""Read explicitly added public HTTPS publisher RSS/Atom feeds."""
import ipaddress
import re
import socket
from urllib.parse import urlsplit

from urllib3 import HTTPSConnectionPool, Timeout
from urllib3.exceptions import HTTPError

MAX_RSS_BYTES = 2 * 1024 * 1024


def article_feed_url(value):
    if not isinstance(value, str):
        raise ValueError("Enter a public HTTPS RSS or Atom URL.")
    value = value.strip()
    if not value:
        return ""
    message = "Enter a public HTTPS RSS or Atom URL (no sign-in or redirects)."
    if len(value) > 1000 or not value.isascii() or re.search(r"[\x00-\x20\x7f\\]", value):
        raise ValueError(message)
    parts = urlsplit(value)
    host = parts.hostname or ""
    if (parts.scheme != "https" or parts.netloc.lower() != host or parts.fragment
            or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?", host)
            or host.endswith((".local", ".localhost", ".internal", ".home.arpa"))):
        raise ValueError(message)
    return parts._replace(netloc=host, path=parts.path or "/").geturl()


def read_article_feed(url):
    parts = urlsplit(article_feed_url(url))
    host = parts.hostname
    if host is None:
        raise ValueError("Enter a public HTTPS RSS or Atom URL.")
    try:
        addresses = [ipaddress.ip_address(item[4][0])
                     for item in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)]
    except OSError as error:
        raise ValueError("The article feed host could not be reached.") from error
    if not addresses or any(not addr.is_global or addr.is_multicast or
                            getattr(addr, "ipv4_mapped", None) or getattr(addr, "sixtofour", None) or
                            getattr(addr, "teredo", None) for addr in addresses):
        raise ValueError("The article feed must resolve only to public internet addresses.")
    # Connect to the verified IP, but require HTTPS identity for the publisher's hostname.
    # No proxies, credentials, re-resolution of the hostname, cookies, or redirects.
    ip = next((address for address in addresses if address.version == 4), addresses[0])
    pool = HTTPSConnectionPool(str(ip), port=443, server_hostname=host, assert_hostname=host,
                               cert_reqs="CERT_REQUIRED",
                               timeout=Timeout(connect=3, read=4), retries=False)
    path = parts.path + ("?" + parts.query if parts.query else "")
    try:
        response = pool.urlopen("GET", path, preload_content=False, redirect=False,
                                headers={"Host": host, "Accept-Encoding": "identity",
                                         "User-Agent": "EzProp feed reader"})
        try:
            if response.status != 200 or response.headers.get("Content-Encoding", "identity") != "identity":
                raise ValueError("Use the final public HTTPS feed URL, not a redirect or sign-in page.")
            raw = response.read(MAX_RSS_BYTES + 1, decode_content=False)
        finally:
            response.close()
    except (OSError, HTTPError) as error:
        raise ValueError("Couldn't load the feed over verified HTTPS.") from error
    finally:
        pool.close()
    if len(raw) > MAX_RSS_BYTES:
        raise ValueError("The article feed is too large.")
    try:
        xml = raw.decode("utf-8-sig")
    except UnicodeError as error:
        raise ValueError("The article feed must use UTF-8.") from error
    if re.search(r"<!\s*(DOCTYPE|ENTITY)\b", xml, re.IGNORECASE):
        raise ValueError("The article feed uses unsupported XML declarations.")
    return xml.encode("utf-8")
