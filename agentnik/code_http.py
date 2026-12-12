"""Bounded HTTP transfers for Code, independent of research extraction."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import unquote_plus, urljoin, urlsplit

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


def prepare_request(args, secrets):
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
                not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,64}", name) or
                not isinstance(value, str) or len(value) > 2048 or
                any(not 32 <= ord(character) <= 126 for character in value)):
            raise ValueError('Invalid, duplicate, or restricted HTTP header.')
        seen.add(lower)
    url = public_url(args['url'])
    block_credentials(url + '\n' + json.dumps(headers, ensure_ascii=False) + '\n' + args['body'], secrets)
    return method, url, headers, args['body'].encode() if args['body'] else None


def exchange(method, url, headers, body, runtime, *, save_response=False):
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
            text = media_type.startswith('text/') or media_type == 'application/json' or media_type.endswith('+json')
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
