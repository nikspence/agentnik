"""Offline coding context compaction and pre-run behavior."""
import copy
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtWidgets import QApplication
from agentnik import core
from agentnik.storage import Store
from agentnik.context_compaction import coding_snapshot,coding_effective_context

CONNECTION={'url':'https://example.test/v1','model':'model','protocol':'chat','stream':False,'context_limit':1280}

class CodingCompactionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def test_context_and_model_settings_open_in_dialogs_and_persist(self):
        from PySide6.QtCore import QTimer
        from agentnik.ui import Window
        with tempfile.TemporaryDirectory() as directory,patch.object(core,'discover',return_value={}),patch.object(core,'environment_connections',return_value={}):
            root=Path(directory);project=root/'project';project.mkdir();store=Store(root/'data');window=Window(store)
            try:
                ident=window.repositories.put(project);session=window.repositories.session(ident);store.save(session);window.open_session(session);tab=window.tabs.currentWidget()
                self.assertIs(tab.roles['heavy'][0].window(),window)
                def context():
                    dialog=self.app.activeModalWidget();self.assertIs(tab.coding_auto_compact.window(),dialog)
                    tab.coding_auto_compact.setChecked(False);dialog.reject()
                QTimer.singleShot(0,context);tab.edit_coding_context()
                self.assertFalse(tab.session['coding_auto_compact'])
                self.assertTrue(tab.coding_auto_compact.isHidden())
                QTimer.singleShot(0,lambda:self.app.activeModalWidget().reject());tab.edit_coding_context()
                saved=store.list_sessions()[0];self.assertFalse(saved['coding_auto_compact'])
            finally:window.close();self.app.processEvents();store.db.close()

    def test_terminal_desktop_code_defaults_preserve_explicit_session_choices(self):
        from agentnik.code_settings import configure_code
        from agentnik.ui import Window

        with tempfile.TemporaryDirectory() as directory, patch.object(core,'discover',return_value={}), patch.object(core,'environment_connections',return_value={}):
            root=Path(directory);project=root/'project';project.mkdir();store=Store(root/'data')
            configure_code(store,['desktop-code','auto-compact','off'])
            configure_code(store,['desktop-code','thinking','on'])
            self.assertIn('image inspection default: off',configure_code(store,['desktop-code','vision']))
            configure_code(store,['desktop-code','vision','on'])
            self.assertIn('image inspection default: on',configure_code(store,['desktop-code']))
            self.assertIn('model thinking display default: on',configure_code(store,['desktop-code']))
            self.assertIn('auto-compaction default: off',configure_code(store,['desktop-code']))
            store.db.close()
            store=Store(root/'data');window=Window(store)
            try:
                ident=window.repositories.put(project)
                first=window.repositories.session(ident)
                store.save(first);window.open_session(first)
                self.assertFalse(window.tabs.currentWidget().coding_auto_compact.isChecked())
                self.assertTrue(window.tabs.currentWidget().show_thinking.isChecked())
                self.assertTrue(window.tabs.currentWidget().vision_enabled.isChecked())
                second=window.repositories.session(ident)
                second['coding_auto_compact']=True
                second['coding_show_thinking']=False
                second['coding_vision_enabled']=False
                store.save(second);window.open_session(second)
                self.assertTrue(window.tabs.currentWidget().coding_auto_compact.isChecked())
                self.assertFalse(window.tabs.currentWidget().show_thinking.isChecked())
                self.assertFalse(window.tabs.currentWidget().vision_enabled.isChecked())
            finally:
                window.close();self.app.processEvents();store.db.close()

    def test_active_window_preserves_newest_round_and_task(self):
        from agentnik.code_agent import CodingRun
        from test_routing import Wire, response, message, function_call
        from test_code_agent import call
        from test_compat_tools import chat, msg
        for protocol in ('ollama','chat','messages','responses'):
            for enabled in (True,False):
                with self.subTest(protocol=protocol,enabled=enabled),tempfile.TemporaryDirectory() as root:
                    Path(root,'previous.txt').write_text('obsolete-data-'*900)
                    Path(root,'latest.txt').write_text('latest-data')
                    c=dict(CONNECTION,protocol=protocol,context_limit=20000)
                    if protocol=='ollama':c.update(protocol='chat',url='http://localhost:11434')
                    events=[];bodies=[]
                    def send(connection,url,body,timeout):
                        bodies.append(copy.deepcopy(body))
                        n=len(bodies);ident='tool-'+str(n)
                        args={'path':'previous.txt' if n==1 else 'latest.txt'}
                        if protocol=='responses':
                            item=dict(function_call(ident,json.dumps(args)),name='read_file')
                            payload=response([item] if n<3 else [message('Done')])
                            payload['usage']['input_tokens']=15000
                        elif protocol=='messages':
                            item={'type':'tool_use','id':ident,'name':'read_file','input':args}
                            payload=msg([item],'tool_use') if n<3 else msg([{'type':'text','text':'Done'}])
                            payload['usage']['input_tokens']=15000
                        elif protocol=='ollama':
                            item={'function':{'name':'read_file','arguments':args}}
                            payload={'message':{'role':'assistant','content':'','tool_calls':[item]} if n<3 else {'role':'assistant','content':'Done'},'prompt_eval_count':15000,'done':True}
                        else:
                            payload=chat(calls=[call('read_file',args,ident)],finish='tool_calls') if n<3 else chat('Done')
                            payload['usage']['prompt_tokens']=15000
                        return Wire(payload,False)
                    run=CodingRun(c,root,'Keep my objective')
                    run.auto_compact=enabled
                    with patch.object(core,'open_request',side_effect=send):run.run(events.append)
                    self.assertEqual(events[-1]['status'],'completed',events[-1])
                    self.assertEqual(len(bodies),3)
                    self.assertIn('obsolete-data',json.dumps(bodies[1]))
                    final=json.dumps(bodies[-1])
                    self.assertEqual('obsolete-data' in final,not enabled)
                    self.assertEqual('Earlier rounds compacted locally' in final,enabled)
                    self.assertIn('Keep my objective',final)
                    self.assertIn('latest-data',final)
                    self.assertIn('previous.txt',final)
                    if enabled and protocol!='ollama':
                        self.assertNotIn('tool-1',final)
                        self.assertIn('tool-2',final)

    def test_failed_run_replaces_old_context_and_resumes_after_reopen(self):
        from agentnik.ui import Window
        from test_routing import Wire
        from test_code_agent import call
        from test_compat_tools import chat
        with tempfile.TemporaryDirectory() as directory,patch.object(core,'discover',return_value={}),patch.object(core,'environment_connections',return_value={}):
            root=Path(directory);project=root/'project';project.mkdir();store=Store(root/'data')
            store.config['connections']={'Gateway':dict(CONNECTION,context_limit=262144)}
            window=Window(store)
            def settle(tab):
                deadline=time.monotonic()+5
                while tab.job and time.monotonic()<deadline:self.app.processEvents();time.sleep(.005)
                self.assertIsNone(tab.job)
            try:
                session=window.repositories.session(window.repositories.put(project))
                session['coding_context']={'task':'Old','answer':'obsolete answer'}
                session['coding_compaction']=coding_snapshot(session['coding_context'],'obsolete summary')
                store.save(session);window.open_session(session);tab=window.tabs.currentWidget()
                tab.roles['heavy'][0].setCurrentIndex(tab.roles['heavy'][0].findData('Gateway'))
                tab.composer.setPlainText('New task')
                edit=call('write_file',{'path':'checkpoint.txt','content':'private tool payload'})
                with patch.object(core,'open_request',side_effect=[Wire(chat('Progress made',calls=[edit],finish='tool_calls'),False),core.EndpointError(500,'private error')]) as endpoint:
                    tab.start_coding();settle(tab)
                    self.assertEqual(endpoint.call_count,2)
                saved=store.list_sessions()[0]
                self.assertEqual(saved['code_state'],'failed')
                self.assertNotIn('coding_compaction',saved)
                self.assertEqual(saved['coding_context']['task'],'New task')
                evidence=saved['coding_context']['answer']
                self.assertIn('checkpoint.txt',evidence)
                self.assertIn('Progress made',evidence)
                self.assertNotIn('private tool payload',evidence)
                self.assertNotIn('private error',evidence)
                window.close_tab(window.tabs.indexOf(tab));window.open_session(saved);tab=window.tabs.currentWidget()
                self.assertTrue(tab.continue_button.isEnabled())
                with patch.object(core,'open_request',return_value=Wire(chat('Done'),False)) as endpoint:
                    tab.continue_button.click();settle(tab)
                    sent=json.dumps(endpoint.call_args.args[2]['messages'])
                    self.assertIn('checkpoint.txt',sent)
                    self.assertNotIn('obsolete summary',sent)
                    self.assertEqual(tab.session['coding_context']['answer'],'Done')
                    self.assertIn('checkpoint.txt',tab.previous_context()['answer'])
            finally:window.close();self.app.processEvents();store.db.close()

    def test_recover_activity_requires_review_and_preserves_machine_scope(self):
        from agentnik.ui import Window
        from PySide6.QtWidgets import QDialog,QPushButton
        with tempfile.TemporaryDirectory() as directory,patch.object(core,'discover',return_value={}),patch.object(core,'environment_connections',return_value={}):
            root=Path(directory);project=root/'project';project.mkdir();store=Store(root/'data')
            window=Window(store)
            try:
                session=window.repositories.session(window.repositories.put(project))
                session.update(code_state='failed',coding_prompt_history=['Verify training'],
                               coding_file_scope='machine',coding_context={'task':'old','answer':'stale'},
                               code_activity=[{'kind':kind,'text':text} for kind,text in [
                                   ('started','Old'),('output','Applied project edit: earlier.txt'),
                                   ('started','New'),('output','Applied project patch: latest.py\nsecret diff'),
                                   ('output','Tool call: run_shell private arguments'),
                                   ('output','Background shell job 123: running'),('finished','HTTP 500')]])
                store.save(session);window.open_session(session);tab=window.tabs.currentWidget()
                def review(dialog):
                    dialog.findChild(QPushButton,'recoverCodingProgress').click()
                    self.assertEqual(session['coding_context']['answer'],'stale')
                    next(b for b in dialog.findChildren(QPushButton) if b.text()=='Save context').click()
                with patch.object(QDialog,'exec',review):tab.edit_coding_context()
                saved=store.list_sessions()[0]
                self.assertEqual(saved['coding_context_file_scope'],'machine')
                self.assertFalse(tab.can_use_previous_context())
                self.assertFalse(tab.can_continue())
                answer=saved['coding_context']['answer']
                self.assertIn('latest.py',answer);self.assertIn('job 123',answer)
                for value in ('earlier.txt','secret diff','private arguments'):self.assertNotIn(value,answer)
            finally:window.close();self.app.processEvents();store.db.close()

    def test_byte_trigger_preserves_steering_and_independent_budgets(self):
        from agentnik.code_progress import RunWindow, RunProgress
        from agentnik.tools import Runtime,Limits
        task={'role':'user','content':'task'}
        steering={'role':'user','content':'new direction'}
        history=[task];window=RunWindow(task,0)
        runtime=Runtime(limits=Limits(context_bytes=12000))
        runtime.requests=5;runtime.calls=4;runtime.context_bytes=9500
        window.start_round(history,8000,None)
        history.extend([{'role':'assistant','content':'a'*7900},steering])
        window.steering.append(steering)
        window.start_round(history,500,None)
        history.append({'role':'assistant','content':'latest'})
        self.assertTrue(window.compact({},history,runtime,RunProgress(),[]))
        self.assertIs(history[0],task);self.assertIs(history[-2],steering)
        self.assertEqual(history[-1]['content'],'latest')
        self.assertGreater(runtime.context_bytes,1500);self.assertLess(runtime.context_bytes,9500)
        self.assertEqual((runtime.calls,runtime.requests),(4,5))

    def test_compaction_scales_with_model_and_run_budget(self):
        from agentnik.context_compaction import should_compact_coding
        context={'task':'Review','answer':'x'*600_000}
        self.assertTrue(should_compact_coding(context,256_000,16_000_000))
        self.assertFalse(should_compact_coding(context,1_000_000,16_000_000))
        self.assertFalse(should_compact_coding(context,None,16_000_000))
        self.assertTrue(should_compact_coding(context,None,700_000))

    def test_summary_is_bound_to_original(self):
        context={'task':'Original task','answer':'Original answer'};saved=copy.deepcopy(context);snap=coding_snapshot(context,'Summary')
        self.assertEqual(coding_effective_context(context,snap)['answer'],'Summary');self.assertEqual(context,saved)
        context['answer']='changed'
        with self.assertRaises(ValueError):coding_effective_context(context,snap)

    def test_auto_compacts_before_followup_and_preserves_original(self):
        from agentnik.ui import Window
        with tempfile.TemporaryDirectory() as directory,patch.object(core,'discover',return_value={}),patch.object(core,'environment_connections',return_value={}):
            root=Path(directory);project=root/'project';project.mkdir();store=Store(root/'data');window=Window(store)
            try:
                ident=window.repositories.put(project);session=window.repositories.session(ident);context={'task':'T'*1600,'answer':'A'*1600};session['coding_context']=context;store.save(session);window.open_session(session);tab=window.tabs.currentWidget()
                tab.composer.setPlainText('Next task');tab.use_context.setChecked(True)
                with patch.object(tab,'role_connection',return_value=CONNECTION),patch.object(core,'run_request',return_value={'text':'Important findings','thinking':'','metrics':{}}) as request,patch('agentnik.code_ui.CodingRun') as run,patch.object(tab,'launch') as launch:
                    tab.start_coding();deadline=time.monotonic()+4
                    while (tab.job or not launch.called) and time.monotonic()<deadline:self.app.processEvents();time.sleep(.005)
                self.assertEqual(request.call_count,1);launch.assert_called_once();self.assertEqual(run.call_args.kwargs['context']['answer'],'Important findings')
                self.assertEqual(tab.session['coding_context'],context);saved=store.list_sessions()[0];self.assertEqual(saved['coding_compaction']['summary'],'Important findings')
            finally:window.close();self.app.processEvents();store.db.close()

    def test_cancellation_does_not_start_run_or_save_late_result(self):
        from agentnik.ui import Window
        with tempfile.TemporaryDirectory() as directory,patch.object(core,'discover',return_value={}),patch.object(core,'environment_connections',return_value={}):
            root=Path(directory);project=root/'project';project.mkdir();store=Store(root/'data');window=Window(store);release=threading.Event();started=threading.Event()
            try:
                ident=window.repositories.put(project);session=window.repositories.session(ident);session['coding_context']={'task':'T'*1600,'answer':'A'*1600};store.save(session);window.open_session(session);tab=window.tabs.currentWidget();tab.composer.setPlainText('Next');tab.use_context.setChecked(True)
                def request(*args):started.set();release.wait(2);return {'text':'Late summary'}
                with patch.object(tab,'role_connection',return_value=CONNECTION),patch.object(core,'run_request',side_effect=request),patch.object(tab,'launch') as launch:
                    tab.start_coding();self.assertTrue(started.wait(1));tab.cancel();release.set()
                    deadline=time.monotonic()+.2
                    while time.monotonic()<deadline:self.app.processEvents();time.sleep(.005)
                    launch.assert_not_called();self.assertNotIn('coding_compaction',tab.session);self.assertEqual(tab.composer.toPlainText(),'Next')
            finally:release.set();window.close();self.app.processEvents();store.db.close()

    def test_edit_and_restore_context_in_manager(self):
        import json
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QPlainTextEdit,QPushButton
        from agentnik.ui import Window
        with tempfile.TemporaryDirectory() as directory,patch.object(core,'discover',return_value={}),patch.object(core,'environment_connections',return_value={}):
            root=Path(directory);project=root/'project';project.mkdir();store=Store(root/'data');window=Window(store)
            try:
                ident=window.repositories.put(project);session=window.repositories.session(ident);session['coding_context']={'task':'Original','answer':'Answer'};store.save(session);window.open_session(session);tab=window.tabs.currentWidget()
                def edit():
                    dialog=self.app.activeModalWidget();fields=dialog.findChildren(QPlainTextEdit);fields[0].setPlainText(json.dumps({'task':'Edited','answer':'Answer'}));fields[1].setPlainText('Saved summary')
                    next(b for b in dialog.findChildren(QPushButton) if b.text()=='Save context').click()
                QTimer.singleShot(0,edit);tab.edit_coding_context()
                saved=store.list_sessions()[0];self.assertEqual(saved['coding_context']['task'],'Edited');self.assertEqual(saved['coding_compaction']['summary'],'Saved summary')
                def restore():
                    dialog=self.app.activeModalWidget();buttons=dialog.findChildren(QPushButton);next(b for b in buttons if b.text()=='Use original context').click();next(b for b in buttons if b.text()=='Save context').click()
                QTimer.singleShot(0,restore);tab.edit_coding_context();self.assertNotIn('coding_compaction',store.list_sessions()[0])
            finally:window.close();self.app.processEvents();store.db.close()

    def test_failed_compaction_preserves_context_and_does_not_launch(self):
        from agentnik.ui import Window
        with tempfile.TemporaryDirectory() as directory,patch.object(core,'discover',return_value={}),patch.object(core,'environment_connections',return_value={}):
            root=Path(directory);project=root/'project';project.mkdir();store=Store(root/'data');window=Window(store)
            try:
                ident=window.repositories.put(project);session=window.repositories.session(ident);context={'task':'T'*1600,'answer':'A'*1600};session['coding_context']=context;store.save(session);window.open_session(session);tab=window.tabs.currentWidget();tab.composer.setPlainText('Follow up');tab.use_context.setChecked(True)
                with patch.object(tab,'role_connection',return_value=CONNECTION),patch.object(core,'run_request',side_effect=ValueError('unavailable')),patch.object(tab,'launch') as launch:
                    tab.start_coding();deadline=time.monotonic()+3
                    while tab.job and time.monotonic()<deadline:self.app.processEvents();time.sleep(.005)
                    launch.assert_not_called()
                self.assertEqual(tab.session['coding_context'],context);self.assertNotIn('coding_compaction',tab.session);self.assertEqual(tab.composer.toPlainText(),'Follow up')
            finally:window.close();self.app.processEvents();store.db.close()
