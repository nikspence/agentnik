"""Offline checks for Code HTTP transfers and project publication."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from agentnik import code_http, core
from agentnik.code_agent import CodingRun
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
    def test_download_rejects_an_incomplete_response(self):
        connection = Mock(sock=None)
        connection.getresponse.return_value = response(b'partial', size=20)
        with (
            patch.object(code_http, 'resolve_public', return_value=('https://example.org/file', [])),
            patch.object(code_http, 'PinnedConnection', return_value=connection),
        ):
            with self.assertRaisesRegex(ResearchError, 'Incomplete'):
                code_http.download('https://example.org/file', Runtime(), ())
        connection.close.assert_called_once()

    def test_code_download_publishes_only_after_approval_and_returns_metadata(self):
        for approved in (False, True):
            with self.subTest(approved=approved), tempfile.TemporaryDirectory() as directory:
                path = Path(directory, 'archive.bin')
                run = CodingRun(dict(C, stream=False), directory, 'Download the archive', web_enabled=True)
                run.configure_interaction(trusted_project=False, hardened_interaction=True)
                requests = [
                    Wire(chat(calls=[call('download_file', {'url': 'https://example.org/archive', 'path': path.name})],
                              finish='tool_calls'), False),
                    Wire(chat('Done'), False),
                ]
                bodies = []

                def send(connection, url, body, timeout):
                    bodies.append(json.loads(json.dumps(body)))
                    return requests.pop(0)

                def emit(event):
                    if event['kind'] == 'operation_proposal':
                        self.assertFalse(path.exists())
                        self.assertTrue(run.decide(event['fingerprint'], approved))

                payload = b'binary-fixture-marker\x00'
                with (
                    patch.object(core, 'open_request', side_effect=send),
                    patch.object(code_http, 'download', return_value=('application/octet-stream', payload)) as fetch,
                ):
                    run.run(emit)
                self.assertEqual(fetch.call_count, int(approved))
                self.assertEqual(path.exists(), approved)
                self.assertNotIn('binary-fixture-marker', json.dumps(bodies))
                if approved:
                    self.assertEqual(path.read_bytes(), payload)
                    self.assertIn('sha256', json.dumps(bodies[-1]))


class HTTPRequestTests(unittest.TestCase):
    def test_head_returns_status_without_reading_body(self):
        connection = Mock(sock=None)
        reply = response(b'unused data')
        reply.status = 405
        reply.read1 = Mock(side_effect=AssertionError('HEAD must not read the body'))
        connection.getresponse.return_value = reply
        with (
            patch.object(code_http, 'resolve_public', return_value=('https://example.org/api?q=1', [])),
            patch.object(code_http, 'PinnedConnection', return_value=connection),
        ):
            result, data = code_http.exchange('HEAD','https://example.org/api?q=1',{},None,Runtime())
        self.assertEqual(result['status'],405)
        self.assertIsNone(data)
        connection.request.assert_called_once_with('HEAD','/api?q=1',body=None,headers={'Accept-Encoding':'identity'})
        reply.read1.assert_not_called()

    def test_api_permissions_are_enforced_before_network(self):
        for method, trusted, approved, expected in (
            ('GET',False,False,1), ('PUT',False,True,0), ('POST',True,False,0),
            ('PUT',True,True,1), ('PATCH',True,True,1), ('DELETE',True,True,1),
        ):
            with self.subTest(method=method,trusted=trusted,approved=approved), tempfile.TemporaryDirectory() as directory:
                run = CodingRun(dict(C, stream=False), directory, 'Test the API', web_enabled=True)
                run.configure_interaction(trusted_project=trusted,hardened_interaction=True)
                args={'method':method,'url':'https://example.org/api','headers':'{}','body':'','path':''}
                replies=[Wire(chat(calls=[call('http_request',args)],finish='tool_calls'),False),Wire(chat('Done'),False)]
                proposals=[]

                def emit(event):
                    if event['kind']=='operation_proposal':
                        proposals.append(event['proposal'])
                        run.decide(event['fingerprint'],approved)

                with (
                    patch.object(core,'open_request',side_effect=replies),
                    patch.object(code_http,'exchange',return_value=({'status':200},b'')) as exchange,
                ):
                    run.run(emit)
                self.assertEqual(exchange.call_count,expected)
                self.assertEqual(len(proposals),int(trusted and method!='GET'))

    def test_request_rejects_authentication_and_transport_headers(self):
        args={'method':'POST','url':'https://example.org/api','body':'{}','path':''}
        for name in ('Authorization','Host','Cookie','Transfer-Encoding'):
            with self.subTest(name=name),self.assertRaisesRegex(ValueError,'restricted'):
                code_http.prepare_request({**args,'headers':json.dumps({name:'fixture'})},())
