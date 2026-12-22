"""Stream public Code downloads to new project files."""
import errno
import hashlib
import http.client
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import unquote_plus, urljoin, urlsplit

from .tools import AccessError, ResearchError
from .web import PinnedConnection, public_url, resolve_public


REDIRECTS = frozenset((301, 302, 303, 307, 308))
CHUNK_BYTES = 256 * 1024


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


def stream_body(response, stream, runtime):
    if response.getheader('Content-Encoding', 'identity').lower() not in ('', 'identity'):
        raise AccessError('Compressed HTTP responses are not accepted')
    length = response.getheader('Content-Length')
    if length is not None:
        if not re.fullmatch(r'[0-9]+', length):
            raise ResearchError('Invalid response length')
        try:
            length = int(length)
        except ValueError:
            raise ResearchError('Invalid response length') from None
    digest = hashlib.sha256()
    size = 0
    while True:
        runtime.check()
        chunk = response.read1(CHUNK_BYTES)
        runtime.check()
        if not chunk:
            break
        stream.write(chunk)
        digest.update(chunk)
        size += len(chunk)
    if length is not None and size != length:
        raise ResearchError('Incomplete HTTP response')
    return {'size_bytes': size, 'content_type': content_type(response), 'sha256': digest.hexdigest()}


def download(url, runtime, secrets, stream):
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
            return stream_body(response, stream, runtime)
        except http.client.HTTPException:
            raise ResearchError('Invalid or incomplete HTTP response') from None
        finally:
            connection.close()
    raise ResearchError('Download redirect limit reached')


def download_file(files, path, url, runtime, secrets, check):
    from .code_agent import _EDIT_LOCK

    url = public_url(url)
    block_credentials(url, secrets)
    check()
    snapshot = destination_snapshot(files, path)
    target = files.path(path)
    identity = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.agentnik-download-', delete=False) as stream:
            temporary = Path(stream.name)
            identity = os.fstat(stream.fileno())
            # The socket timeout bounds idle reads. Only the caller can publish a completed transfer.
            result = runtime.wait(lambda: download(url, runtime, secrets, stream),
                                  request_seconds=runtime.limits.turn_seconds)
            stream.flush()
            os.fsync(stream.fileno())
        with _EDIT_LOCK:
            check()
            if destination_snapshot(files, path) != snapshot or not os.path.samestat(identity, temporary.lstat()):
                raise ResearchError('Download destination changed.')
            os.link(temporary, target)
        return {'path': path, **result}
    except OSError as exc:
        if exc.errno in (errno.ENOSPC, getattr(errno, 'EDQUOT', errno.ENOSPC)):
            raise ResearchError('Insufficient disk space for download') from None
        raise
    finally:
        if identity is not None:
            try:
                if os.path.samestat(identity, temporary.lstat()):
                    temporary.unlink()
            except FileNotFoundError:
                pass
