"""Bounded HTTP transfers for Code, independent of research extraction."""
import hashlib
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import tempfile
from dataclasses import dataclass, field
from urllib.parse import quote, quote_plus, unquote_plus, urljoin, urlsplit, urlunsplit

from .tools import AccessError, ResearchError
from .web import PinnedConnection, public_url, read_bounded, resolve_public


MAX_DOWNLOAD_BYTES = 10_000_000
MAX_REQUEST_BYTES = 128_000
MAX_PREVIEW_BYTES = 32_000
REDIRECTS = frozenset((301, 302, 303, 307, 308))
READ_METHODS = frozenset(('GET', 'HEAD'))
METHODS = READ_METHODS | {'POST', 'PUT', 'PATCH', 'DELETE'}
FORBIDDEN_HEADERS = frozenset((
    'authorization', 'connection', 'content-length', 'cookie', 'expect', 'host',
    'proxy-authorization', 'proxy-connection', 'te', 'trailer', 'transfer-encoding',
    'upgrade', 'accept-encoding',
))
RESPONSE_HEADERS = ('content-length', 'etag', 'last-modified', 'retry-after', 'allow')
HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,64}")


def split_http_url(url):
    if len(url) > 2048 or any(not 33 <= ord(character) <= 126 or character == '\\' for character in url):
        raise ValueError('Invalid HTTP URL. Use percent escapes for spaces and non-ASCII characters.')
    parsed = urlsplit(url)
    if (parsed.scheme not in ('http', 'https') or not parsed.hostname or
            parsed.username is not None or parsed.password is not None or parsed.fragment or
            '%' in parsed.hostname or parsed.port == 0 or parsed.netloc.endswith(':')):
        raise ValueError('Use an HTTP(S) URL without embedded credentials or a fragment.')
    port = parsed.port or (443 if parsed.scheme == 'https' else 80)
    host = parsed.hostname.rstrip('.').lower()
    if not host:
        raise ValueError('HTTP host is missing.')
    try:
        host = ipaddress.ip_address(host).compressed
    except ValueError:
        if not re.fullmatch(r'[a-z0-9-]+(?:\.[a-z0-9-]+)*', host):
            raise ValueError('Invalid HTTP host.') from None
    authority = f'[{host}]' if ':' in host else host
    if port != (443 if parsed.scheme == 'https' else 80):
        authority += f':{port}'
    origin = urlunsplit((parsed.scheme, authority, '', '', ''))
    return origin, urlunsplit((parsed.scheme, authority, parsed.path or '/', parsed.query, ''))


@dataclass(frozen=True)
class HttpTarget:
    origin: str
    header: str = ''
    value: str = field(default='', repr=False)

    @classmethod
    def create(cls, url, header='', value=''):
        origin, normalized = split_http_url(url)
        if normalized != origin + '/':
            raise ValueError('Enter only a scheme, host, and optional port for the HTTP target.')
        if value:
            header = header or 'Authorization'
            if (not origin.startswith('https://') or not HEADER_NAME.fullmatch(header) or
                    header.lower() in FORBIDDEN_HEADERS - {'authorization'} or
                    len(value) > 2048 or any(not 32 <= ord(character) <= 126 for character in value)):
                raise ValueError('A credential requires HTTPS and a valid header name and value.')
        elif header:
            raise ValueError('A credential header requires a value.')
        return cls(origin, header, value)

    def secrets(self):
        if not self.value:
            return ()
        scheme, _, token = self.value.partition(' ')
        values = (self.value, token) if scheme.lower() in ('bearer','basic') and token else (self.value,)
        return tuple(dict.fromkeys(
            variant for value in values for variant in
            (value, json.dumps(value)[1:-1], quote(value, safe=''), quote_plus(value))
        ))


def configured_addresses(url, target, runtime):
    origin, normalized = split_http_url(url)
    if origin != target.origin:
        raise AccessError('Request is outside the configured HTTP target.')
    parsed = urlsplit(normalized)
    addresses = runtime.wait(lambda: socket.getaddrinfo(
        parsed.hostname, parsed.port or (443 if parsed.scheme == 'https' else 80), type=socket.SOCK_STREAM))
    if not addresses:
        raise AccessError('Configured HTTP target has no address.')
    for address in addresses:
        ip = ipaddress.ip_address(address[4][0])
        if ip.is_unspecified or ip.is_link_local or ip.is_multicast or getattr(ip,'ipv4_mapped',None):
            raise AccessError('Configured HTTP target resolved to a restricted address.')
    return normalized, addresses


def destination_snapshot(files, path):
    target = files.path(path)
    if not target.parent.is_dir() or target.exists():
        raise ValueError('Choose a new project file in an existing directory.')
    return files.proposed_target(path)


def block_credentials(value, secrets):
    decoded = unquote_plus(value)
    if any(secret and (secret in value or secret in decoded) for secret in secrets):
        raise AccessError('Credential transmission blocked')


def content_type(response):
    value = response.getheader('Content-Type', '').split(';', 1)[0].strip().lower()
    return value if re.fullmatch(r'[a-z0-9!#$&^_.+-]{1,64}/[a-z0-9!#$&^_.+-]{1,64}', value) else ''


def request_target(url):
    parsed = urlsplit(url)
    return parsed.path + ('?' + parsed.query if parsed.query else '')


def prepare_request(args, secrets, target=None):
    method = args['method'].upper()
    if method not in METHODS or method in READ_METHODS and args['body']:
        raise ValueError('Choose GET, HEAD, POST, PUT, PATCH, or DELETE. GET and HEAD take no body.')
    if method == 'HEAD' and args['path']:
        raise ValueError('HEAD has no response body to save.')
    if len(args['body'].encode()) > MAX_REQUEST_BYTES or len(args['headers'].encode()) > 8000:
        raise ValueError('HTTP request exceeds the body or header size limit.')
    try:
        headers = json.loads(args['headers'] or '{}')
    except (ValueError, RecursionError):
        raise ValueError('headers must be a JSON object of strings.') from None
    if not isinstance(headers, dict) or len(headers) > 20:
        raise ValueError('headers must be a JSON object of at most 20 strings.')
    seen = set()
    for name, value in headers.items():
        lower = name.lower()
        if (lower in FORBIDDEN_HEADERS or lower in seen or
                not HEADER_NAME.fullmatch(name) or
                not isinstance(value, str) or len(value) > 2048 or
                any(not 32 <= ord(character) <= 126 for character in value)):
            raise ValueError('Invalid, duplicate, or restricted HTTP header.')
        seen.add(lower)
    origin, normalized = split_http_url(args['url'])
    configured = target if target and target.origin == origin else None
    if configured and configured.header.lower() in seen:
        raise ValueError('The configured credential header cannot be overridden.')
    url = normalized if configured else public_url(normalized)
    block_credentials(url + '\n' + json.dumps(headers, ensure_ascii=False) + '\n' + args['body'], secrets)
    return method, url, headers, args['body'].encode() if args['body'] else None


def exchange(method, url, headers, body, runtime, *, save_response=False, target=None):
    if target and split_http_url(url)[0] == target.origin:
        url, addresses = configured_addresses(url, target, runtime)
        if target.value:
            headers = {**headers, target.header: target.value}
        connection = PinnedConnection(url, addresses, runtime.timeout(), require_tls_verification=bool(target.value))
    else:
        url, addresses = resolve_public(url, runtime)
        connection = PinnedConnection(url, addresses, runtime.timeout())
    try:
        connection.request(method, request_target(url), body=body, headers={**headers, 'Accept-Encoding': 'identity'})
        response = connection.getresponse()
        runtime.check()
        media_type = content_type(response)
        result = {'status': response.status, 'content_type': media_type}
        selected_headers = {name: response.getheader(name) for name in RESPONSE_HEADERS}
        result['headers'] = {name: value[:512] for name, value in selected_headers.items() if isinstance(value, str)}
        if response.status in REDIRECTS:
            result['notice'] = 'Redirect received. No follow-up request was sent.'
        suppress = method == 'HEAD' or response.status in REDIRECTS | {204, 304}
        data = b'' if suppress else read_bounded(
            response, connection, runtime, allow_partial=not save_response,
            byte_limit=MAX_DOWNLOAD_BYTES if save_response else MAX_PREVIEW_BYTES,
            require_complete=save_response,
        )
        if not save_response and data:
            text = (media_type.startswith('text/') or media_type in ('application/json','application/xml','application/x-ndjson')
                    or media_type.endswith(('+json','+xml')))
            if text:
                result.update(text=data.decode('utf-8', 'replace'), truncated=data.truncated)
            else:
                result['notice'] = 'Binary response omitted. Provide a project path to save future response bytes.'
        return result, None if suppress else data
    except http.client.HTTPException:
        raise ResearchError('Invalid or incomplete HTTP response. The request may have reached the server.') from None
    finally:
        connection.close()


def download(url, runtime, secrets):
    for hop in range(runtime.limits.redirects + 1):
        url = public_url(url)
        block_credentials(url, secrets)
        url, addresses = resolve_public(url, runtime)
        connection = PinnedConnection(url, addresses, runtime.timeout())
        try:
            connection.request('GET', request_target(url), headers={'Accept-Encoding': 'identity'})
            response = connection.getresponse()
            runtime.check()
            if response.status in REDIRECTS and hop < runtime.limits.redirects:
                location = response.getheader('Location')
                if not location:
                    raise ResearchError('Download redirect has no destination')
                url = urljoin(url, location)
                continue
            if response.status != 200:
                raise ResearchError(f'Download returned HTTP {response.status}')
            data = read_bounded(response, connection, runtime, byte_limit=MAX_DOWNLOAD_BYTES, require_complete=True)
            return content_type(response), data
        except http.client.HTTPException:
            raise ResearchError('Invalid or incomplete HTTP response') from None
        finally:
            connection.close()
    raise ResearchError('Download redirect limit reached')


def publish(files, path, snapshot, data, media_type, check):
    from .code_agent import _EDIT_LOCK

    with _EDIT_LOCK:
        check()
        if destination_snapshot(files, path) != snapshot:
            raise ValueError('Download destination changed.')
        target = files.path(path)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.agentnik-download-', delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            check()
            if destination_snapshot(files, path) != snapshot:
                raise ValueError('Download destination changed.')
            os.link(temporary, target)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    return {'path': path, 'size_bytes': len(data), 'content_type': media_type,
            'sha256': hashlib.sha256(data).hexdigest()}
