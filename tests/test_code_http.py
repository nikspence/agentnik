"""Offline checks for Code HTTP transfers and project publication."""
import io
import errno
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from agentnik import code_http, core
from agentnik.code_agent import CodingRun, ProjectFiles
from agentnik.tools import ResearchError, Runtime
from test_code_agent import C, call
from test_compat_tools import chat
from test_routing import Wire


def response(data, size=None):
    result = Mock(status=200)
    result.read1 = io.BytesIO(data).read1
    headers = {'Content-Length': str(len(data) if size is None else size),
               'Content-Type': 'application/octet-stream'}
    result.getheader.side_effect = lambda key, default=None: headers.get(key, default)
    return result


class DownloadTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.files = ProjectFiles(self.root)
        self.path = self.root / 'archive.bin'
        self.url = 'https://example.org/archive'
        self.connection = Mock(sock=None)
        self.enterContext(patch.object(code_http, 'resolve_public', return_value=(self.url, [])))
        self.enterContext(patch.object(code_http, 'PinnedConnection', return_value=self.connection))

    def fetch(self, reply, runtime=None, check=lambda: None):
        self.connection.getresponse.return_value = reply
        return code_http.download_file(self.files, self.path.name, self.url, runtime or Runtime(), (), check)

    def test_large_download_with_and_without_length(self):
        chunk = b'x' * code_http.CHUNK_BYTES
        count = 48
        size = len(chunk) * count
        for length in (str(size), None):
            with self.subTest(length=length):
                reply = Mock(status=200)
                reply.getheader.side_effect = lambda key, default=None: length if key == 'Content-Length' else default
                reply.read1.side_effect = [chunk] * count + [b'']
                result = self.fetch(reply)
                self.assertEqual(result['size_bytes'], size)
                self.assertEqual(self.path.stat().st_size, size)
                with self.path.open('rb') as stream:
                    self.assertEqual(result['sha256'], hashlib.file_digest(stream, 'sha256').hexdigest())
                self.path.unlink()

    def test_download_rejects_an_incomplete_response(self):
        with self.assertRaisesRegex(ResearchError, 'Incomplete'):
            self.fetch(response(b'partial', size=20))
        self.connection.close.assert_called_once()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_no_space_cleans_up(self):
        with patch.object(code_http.os, 'fsync', side_effect=OSError(errno.ENOSPC, 'full')):
            with self.assertRaisesRegex(ResearchError, 'disk space'):
                self.fetch(response(b'content'))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_cancellation_prevents_publication(self):
        runtime = Runtime()
        reply = response(b'content')
        reply.read1 = Mock(side_effect=lambda size: runtime.cancel.set() or b'content')
        with self.assertRaises(InterruptedError):
            self.fetch(reply, runtime)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_existing_or_concurrent_destination_is_preserved(self):
        def create_destination():
            if self.connection.request.called:
                self.path.write_bytes(b'other')

        with self.assertRaises(ValueError):
            self.fetch(response(b'content'), check=create_destination)
        with self.assertRaises(ValueError):
            self.fetch(response(b'content'))
        self.connection.request.assert_called_once()
        self.assertEqual(self.path.read_bytes(), b'other')
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_replaced_temporary_file_is_neither_published_nor_deleted(self):
        replaced = self.root / 'original'

        def swap():
            if self.connection.request.called:
                temporary = next(self.root.glob('.agentnik-download-*'))
                temporary.rename(replaced)
                temporary.write_bytes(b'other')

        with self.assertRaisesRegex(ResearchError, 'destination changed'):
            self.fetch(response(b'content'), check=swap)
        self.assertFalse(self.path.exists())
        self.assertEqual(next(self.root.glob('.agentnik-download-*')).read_bytes(), b'other')

    def test_redirect_to_private_address_is_blocked(self):
        reply = Mock(status=302)
        reply.getheader.return_value = 'http://127.0.0.1/private'
        with self.assertRaises(ResearchError):
            self.fetch(reply)
        self.connection.request.assert_called_once()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_code_download_skips_approval_and_returns_only_metadata(self):
        for trusted in (False, True):
            with self.subTest(trusted=trusted):
                run = CodingRun(dict(C, stream=False), str(self.root), 'Download the archive', web_enabled=True)
                run.configure_interaction(trusted_project=trusted, hardened_interaction=True, review_project_edits=True)
                args = {'url': self.url, 'path': self.path.name}
                requests = [
                    Wire(chat(calls=[call('download_file', args)], finish='tool_calls'), False),
                    Wire(chat('Done'), False),
                ]
                bodies = []

                def send(connection, url, body, timeout):
                    bodies.append(json.loads(json.dumps(body)))
                    return requests.pop(0)

                events = []

                def emit(event):
                    events.append(event['kind'])
                    if event['kind'] == 'operation_proposal':
                        run.decide(event['fingerprint'], False)

                payload = b'binary-fixture-marker\x00'
                self.connection.getresponse.return_value = response(payload)
                with patch.object(core, 'open_request', side_effect=send):
                    run.run(emit)
                self.assertNotIn('operation_proposal', events)
                self.assertNotIn('http_request', json.dumps(bodies[0]['tools']))
                self.assertIn('download_file', json.dumps(bodies[0]['tools']))
                self.assertNotIn('binary-fixture-marker', json.dumps(bodies))
                self.assertEqual(self.path.read_bytes(), payload)
                self.assertIn('sha256', json.dumps(bodies[-1]))
                self.path.unlink()
