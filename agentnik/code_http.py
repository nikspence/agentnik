"""Bounded HTTP transfers for Code, independent of research extraction."""
import hashlib
import http.client
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import unquote_plus, urljoin, urlsplit

from .tools import AccessError, ResearchError
from .web import PinnedConnection, public_url, read_bounded, resolve_public


MAX_DOWNLOAD_BYTES = 10_000_000
REDIRECTS = frozenset((301, 302, 303, 307, 308))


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


def download(url, runtime, secrets):
    for hop in range(runtime.limits.redirects + 1):
        url = public_url(url)
        block_credentials(url, secrets)
        url, addresses = resolve_public(url, runtime)
        connection = PinnedConnection(url, addresses, runtime.timeout())
        parsed = urlsplit(url)
        target = parsed.path + ('?' + parsed.query if parsed.query else '')
        try:
            connection.request('GET', target, headers={'Accept-Encoding': 'identity'})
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
