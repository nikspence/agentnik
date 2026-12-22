"""Offline model and local process tests for session-owned background commands."""
import json
import os
import time
import unittest
from unittest.mock import patch

from agentnik import core, shell
from agentnik.code_agent import CodingRun
from agentnik.code_terminal import drive_run
from agentnik.shell_jobs import ShellJobs, JobError
from agentnik.tools import Runtime
from test_code_agent import C, Wire, call, chat
from test_shell import RetryingTemporaryDirectory

# Hosted Windows runners can take over 15 seconds to start PowerShell.
SHELL_START_TIMEOUT = 60 if os.name == 'nt' else 15
WAIT = "Write-Output 'ready'; Start-Sleep -Seconds 60" if os.name == 'nt' else 'echo ready; sleep 60'


class BackgroundJobs(unittest.TestCase):
    def setUp(self):
        directory = RetryingTemporaryDirectory()
        self.root = directory.name
        self.addCleanup(directory.cleanup)
        self.jobs = ShellJobs()
        self.addCleanup(self.close_jobs)

    def close_jobs(self):
        # close() signals the workers asynchronously, including on test failure.
        self.jobs.close()
        deadline = time.monotonic() + 15
        while self.jobs.active() and time.monotonic() < deadline:
            time.sleep(.05)
        self.assertFalse(self.jobs.active(), self.jobs.list())

    def launch(self, command=WAIT, seconds=0, runtime=None, secrets=()):
        job = self.jobs.start(command, self.root, runtime or Runtime(), shell.snapshot_environment(),
                              shell.shell_path(), seconds, secrets)
        return job['job_id']

    def wait(self, key, predicate, timeout=15):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            job = self.jobs.get(key, 'output')
            if predicate(job):
                return job
            time.sleep(.05)
        self.fail(str(self.jobs.list()))

    def test_live_output_stop_and_session_isolation(self):
        key = self.launch()
        self.wait(key, lambda j: 'ready' in j['output'], SHELL_START_TIMEOUT)
        self.assertEqual(self.jobs.list()[0]['status'], 'running')
        self.assertNotIn('output', self.jobs.get(key))
        with self.assertRaises(JobError):
            ShellJobs().get(key, 'kill')
        with self.assertRaises(JobError):
            self.jobs.get(str(os.getpid()), 'kill')
        self.jobs.get(key, 'stop')
        self.wait(key, lambda j: j['status']=='stopped')
        self.assertFalse(self.jobs.active())

    def test_timeout_and_cancel(self):
        key = self.launch(seconds=1)
        self.wait(key, lambda j: j['status']=='timed_out')
        runtime = Runtime()
        key = self.launch(runtime=runtime)
        runtime.cancel.set()
        self.wait(key, lambda j: j['status']=='cancelled')

    def test_tail_and_redaction_after_exit(self):
        command = ("Write-Output ('X'*40000); Write-Output 'secret-fixture'; Write-Output 'last'; exit 7"
                   if os.name=='nt' else "printf '%40000s' x; echo secret-fixture; echo last; exit 7")
        key = self.launch(command, secrets=['secret-fixture'])
        job = self.wait(key, lambda j: j['exit_code'] is not None, SHELL_START_TIMEOUT)
        self.assertEqual(job['exit_code'], 7)
        self.assertEqual(job['status'], 'failed')
        self.assertTrue(job['truncated'])
        self.assertTrue(job['output'].strip().endswith('last'))
        self.assertNotIn('secret-fixture', str(job))
        self.assertIn('[redacted]', job['output'])

    def model(self, name, args, *, approve=True, trusted=True):
        run = CodingRun(dict(C,stream=False), self.root, 'Test shell')
        run.configure_interaction(trusted_project=trusted, shell_jobs=self.jobs)
        replies = [Wire(chat(calls=[call(name,args)],finish='tool_calls'),False), Wire(chat('Done'),False)]
        results = []
        def send(c,url,body,timeout):
            if body['messages'][-1]['role']=='tool':
                results.append(json.loads(body['messages'][-1]['content']))
            return replies.pop(0)
        with patch.object(core,'open_request',side_effect=send),patch('builtins.input',return_value='y' if approve else 'n'):
            response = drive_run(run, write=lambda *a,**kw:None)
        self.assertEqual(response['status'],'completed')
        return results[0]

    def test_followup_model_can_read_and_kill_only_approved_jobs(self):
        args = dict(path='.',command=WAIT,background='true')
        self.assertFalse(self.model('run_shell',args,approve=False)['approved'])
        self.assertFalse(self.jobs.list())
        self.assertIn('error',self.model('run_shell',args,trusted=False))
        self.assertFalse(self.jobs.list())
        key = self.model('run_shell',args)['job_id']
        self.wait(key, lambda j:'ready' in j['output'], SHELL_START_TIMEOUT)
        def query(action, **options):
            return self.model('shell_job',dict(action=action,job_id='' if action=='list' else key),**options)
        self.assertEqual(query('list')['jobs'][0]['job_id'],key)
        self.assertEqual(query('status')['status'],'running')
        self.assertIn('ready',query('output')['output'])
        self.assertIn('error',query('output',trusted=False))
        self.assertFalse(query('kill',approve=False)['approved'])
        self.assertTrue(self.jobs.active())
        query('kill')
        self.wait(key, lambda j:j['status']=='killed')

    def test_invalid_background_never_launches(self):
        response = self.model('run_shell', dict(path='.',command=WAIT,background='maybe'))
        self.assertIn('error',response)
        self.assertFalse(self.jobs.list())
