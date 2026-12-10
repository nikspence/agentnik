import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from agentnik.mcp_support import MCP_ENV_CREDENTIAL_SERVICE, resolve_server_environment, validate_servers


class MCPEnvironmentOverridesTests(unittest.TestCase):
    def profile(self):
        return {'name': 'Local', 'command': sys.executable, 'args': [], 'enabled': True}

    def test_resolve_many_overrides_and_keep_ordinary_values_out_of_secret_filter(self):
        profile = dict(self.profile(), env={'MAPPED': 'MCP_TEST_SOURCE'},
                       env_values={'MCP_TEST_OVERRIDE': '', **{f'VAR_{i}': 'localhost' for i in range(40)}},
                       env_credentials={'DB_PASSWORD': 'a' * 32})
        validate_servers([profile])
        with patch.dict(os.environ, {'MCP_TEST_SOURCE': 'mapped-value', 'MCP_TEST_OVERRIDE': 'parent'}), \
             patch('keyring.get_password', return_value='credential-value') as get:
            values, secrets = resolve_server_environment(profile)
            self.assertEqual(values['MCP_TEST_OVERRIDE'], '')
            self.assertEqual(values['VAR_39'], 'localhost')
            self.assertEqual(values['MAPPED'], 'mapped-value')
            self.assertEqual(values['DB_PASSWORD'], 'credential-value')
            self.assertEqual(set(secrets), {'mapped-value', 'credential-value'})
            self.assertEqual(os.environ['MCP_TEST_OVERRIDE'], 'parent')
            get.assert_called_once_with(MCP_ENV_CREDENTIAL_SERVICE, 'a' * 32)
        with patch.dict(os.environ, {'MCP_TEST_SOURCE': 'mapped-value'}), patch('keyring.get_password', return_value=None):
            with self.assertRaisesRegex(ValueError, 'credential.*unavailable'):
                resolve_server_environment(profile)

    def test_invalid_or_duplicate_names_are_rejected(self):
        for fields in (
            {'env_values': {'BAD=NAME': 'value'}},
            {'env_values': {'NAME': 'value'}, 'env_credentials': {'name': 'a' * 32}},
            {'env': {'NAME': 'SOURCE'}, 'env_values': {'name': ''}},
            {'env_credentials': {'NAME': 'not-an-id'}},
        ):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                validate_servers([dict(self.profile(), **fields)])

    def test_terminal_child_receives_overrides_without_changing_parent(self):
        from agentnik.mcp_terminal import TerminalMCPBridge
        from agentnik.tools import Limits, Runtime

        source = """import json, os, sys
for line in sys.stdin:
    request = json.loads(line)
    method = request['method']
    if method.startswith('notifications/'):
        continue
    reply = {'jsonrpc': '2.0', 'id': request['id']}
    if method == 'server/discover':
        reply['error'] = {'code': -32601, 'message': 'unsupported'}
    elif method == 'initialize':
        assert os.environ['MCP_TEST_PASSWORD'] == 'credential-value'
        assert os.environ['MCP_TEST_INHERITED'] == 'inherited'
        assert os.environ['MCP_TEST_EMPTY'] == ''
        reply['result'] = {'protocolVersion': request['params']['protocolVersion'],
                           'serverInfo': {'name': os.environ['MCP_TEST_HOST'], 'version': '1'},
                           'capabilities': {}}
    print(json.dumps(reply), flush=True)
"""
        with tempfile.TemporaryDirectory() as folder, patch('keyring.get_password', return_value='credential-value'), \
             patch.dict(os.environ, {'MCP_TEST_HOST': 'parent', 'MCP_TEST_INHERITED': 'inherited', 'MCP_TEST_EMPTY': 'parent'}):
            script = Path(folder) / 'server.py'
            script.write_text(source, encoding='utf-8')
            profile = dict(self.profile(), args=[str(script)], timeout_seconds=5,
                           env_values={'mcp_test_host' if os.name == 'nt' else 'MCP_TEST_HOST': 'localhost', 'MCP_TEST_EMPTY': ''},
                           env_credentials={'MCP_TEST_PASSWORD': 'a' * 32})
            bridge = TerminalMCPBridge(profile)
            try:
                result = bridge.request('discover', {}, Runtime(threading.Event(), Limits()))
                self.assertEqual(result.get('name'), 'localhost', result)
                self.assertEqual(os.environ['MCP_TEST_HOST'], 'parent')
            finally:
                bridge.close_from_worker()

    def test_editor_masks_and_persists_credentials_with_rollback_and_cleanup(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox, QWidget
        from agentnik.mcp_local import LocalSession
        from agentnik.mcp_ui import MCPServers
        from agentnik.storage import Store

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder, patch('keyring.set_password') as put, \
             patch('keyring.delete_password') as delete, patch.object(QMessageBox, 'warning') as warning:
            parent = QWidget()
            parent.store = store = Store(folder)
            dialog = MCPServers(parent)
            try:
                dialog.name.setText('Local')
                dialog.command.setText(sys.executable)
                dialog.add_environment_row('DB_HOST', 'localhost')
                dialog.add_environment_row('DB_PASSWORD')
                _, _, host, _, _ = dialog.env_rows[0]
                _, _, password, credential, _ = dialog.env_rows[1]
                self.assertEqual(host.echoMode(), QLineEdit.EchoMode.Normal)
                credential.setChecked(True)
                self.assertEqual(password.echoMode(), QLineEdit.EchoMode.Password)
                password.setText('original-password-fixture')
                dialog.save()
                profile = store.config['mcp_servers'][0]
                ident = profile['env_credentials']['DB_PASSWORD']
                put.assert_called_once_with(MCP_ENV_CREDENTIAL_SERVICE, ident, 'original-password-fixture')
                self.assertNotIn('original-password-fixture', store.config_path.read_text(encoding='utf-8'))
                self.assertEqual(profile['env_values'], {'DB_HOST': 'localhost'})
                self.assertEqual(dialog.env_rows[1][2].text(), '')
                self.assertEqual(dialog.env_rows[1][2].echoMode(), QLineEdit.EchoMode.Password)
                self.assertTrue(dialog.form_matches(profile))
                with patch('keyring.get_password', return_value='original-password-fixture'), patch.object(LocalSession, 'start') as start:
                    dialog.test()
                    start.assert_called_once()
                    child_env = dialog.process.process.processEnvironment()
                    self.assertEqual(child_env.value('DB_HOST'), 'localhost')
                    self.assertEqual(child_env.value('DB_PASSWORD'), 'original-password-fixture')
                    self.assertEqual(dialog.process.environment_secrets, ['original-password-fixture'])
                    dialog.finish_test('Fixture complete')
                dialog.save()
                self.assertEqual(put.call_count, 1)

                dialog.env_rows[1][2].setText('replacement-password-fixture')
                self.assertFalse(dialog.form_matches(profile))
                with patch.object(store, 'flush', side_effect=OSError):
                    dialog.save()
                warning.assert_called_once()
                self.assertEqual(store.config['mcp_servers'], [profile])
                failed_ident = put.call_args.args[1]
                delete.assert_called_once_with(MCP_ENV_CREDENTIAL_SERVICE, failed_ident)
                self.assertNotEqual(failed_ident, ident)
                dialog.save()
                delete.assert_called_with(MCP_ENV_CREDENTIAL_SERVICE, ident)
                replacement = store.config['mcp_servers'][0]['env_credentials']['DB_PASSWORD']
                with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes):
                    dialog.remove()
                delete.assert_called_with(MCP_ENV_CREDENTIAL_SERVICE, replacement)
                self.assertEqual(store.config['mcp_servers'], [])
            finally:
                dialog.close()
                parent.close()
                app.processEvents()
                store.db.close()
