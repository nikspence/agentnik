"""Bounded, explicitly approved shell execution; not an OS sandbox."""
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import threading
import time
from .tools import LimitError
from .code_limits import FIELDS

MAX_OUTPUT = 32000
DEFAULT_SECONDS = FIELDS['shell_seconds'][0]
_ANSI = re.compile(r'\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\)|[@-_])')


class WindowsJob:
    """Terminate the process tree on cancellation or when the job is closed."""
    def __init__(self):
        import ctypes
        from ctypes import wintypes
        class Basic(ctypes.Structure):
            _fields_=[('PerProcessUserTimeLimit',ctypes.c_int64),('PerJobUserTimeLimit',ctypes.c_int64),('LimitFlags',wintypes.DWORD),('MinimumWorkingSetSize',ctypes.c_size_t),('MaximumWorkingSetSize',ctypes.c_size_t),('ActiveProcessLimit',wintypes.DWORD),('Affinity',ctypes.c_size_t),('PriorityClass',wintypes.DWORD),('SchedulingClass',wintypes.DWORD)]
        class IO(ctypes.Structure):
            _fields_=[(name,ctypes.c_uint64) for name in ('ReadOperationCount','WriteOperationCount','OtherOperationCount','ReadTransferCount','WriteTransferCount','OtherTransferCount')]
        class Extended(ctypes.Structure):
            _fields_=[('BasicLimitInformation',Basic),('IoInfo',IO),('ProcessMemoryLimit',ctypes.c_size_t),('JobMemoryLimit',ctypes.c_size_t),('PeakProcessMemoryUsed',ctypes.c_size_t),('PeakJobMemoryUsed',ctypes.c_size_t)]
        self.kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        self.kernel.CreateJobObjectW.argtypes=[ctypes.c_void_p,wintypes.LPCWSTR];self.kernel.CreateJobObjectW.restype=wintypes.HANDLE
        self.kernel.SetInformationJobObject.argtypes=[wintypes.HANDLE,ctypes.c_int,ctypes.c_void_p,wintypes.DWORD];self.kernel.SetInformationJobObject.restype=wintypes.BOOL
        self.kernel.AssignProcessToJobObject.argtypes=[wintypes.HANDLE,wintypes.HANDLE];self.kernel.AssignProcessToJobObject.restype=wintypes.BOOL
        self.kernel.CloseHandle.argtypes=[wintypes.HANDLE];self.kernel.CloseHandle.restype=wintypes.BOOL
        self.handle=self.kernel.CreateJobObjectW(None,None)
        if not self.handle:raise OSError(ctypes.get_last_error(),'Cannot create process job')
        info=Extended();info.BasicLimitInformation.LimitFlags=0x2000
        if not self.kernel.SetInformationJobObject(self.handle,9,ctypes.byref(info),ctypes.sizeof(info)):
            self.close();raise OSError(ctypes.get_last_error(),'Cannot configure process job')

    def assign(self,process):
        import ctypes
        if not self.kernel.AssignProcessToJobObject(self.handle,int(process._handle)):
            raise OSError(ctypes.get_last_error(),'Cannot isolate command process tree')

    def assign_pid(self,pid):
        import ctypes
        from ctypes import wintypes
        self.kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];self.kernel.OpenProcess.restype=wintypes.HANDLE
        handle=self.kernel.OpenProcess(0x0100|0x0001,False,int(pid))
        if not handle:raise OSError(ctypes.get_last_error(),'Cannot open owned process for cleanup')
        try:
            if not self.kernel.AssignProcessToJobObject(self.handle,handle):raise OSError(ctypes.get_last_error(),'Cannot isolate owned process tree')
        finally:self.kernel.CloseHandle(handle)

    def close(self):
        if self.handle:self.kernel.CloseHandle(self.handle);self.handle=None


def shell_path():
    if os.name=='nt':return str(Path(os.environ.get('SystemRoot',r'C:\Windows'))/'System32'/'WindowsPowerShell'/'v1.0'/'powershell.exe')
    return '/bin/sh'


def snapshot_environment():
    """Capture the launching user's environment for review and execution."""
    return dict(os.environ)


def review_seconds(runtime, timeout_seconds):
    """Show the shortest active deadline at the time of review."""
    now = time.monotonic()
    remaining = min(timeout_seconds or math.inf, runtime.started + runtime.limits.turn_seconds - now)
    if runtime.external_deadline is not None:
        remaining = min(remaining, runtime.external_deadline - now)
    return 'unlimited' if math.isinf(remaining) else max(0, int(remaining))


def clean_output(data):
    text=_ANSI.sub('',data.decode('utf-8','replace'))
    return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]','',text)


def execute(command,cwd,runtime,environment=None,program=None,*,timeout_seconds=DEFAULT_SECONDS,background=None):
    """Execute with closed stdin, bounded captured output, and process-tree cleanup."""
    runtime.check();shell=program or shell_path()
    environment=snapshot_environment() if environment is None else dict(environment)
    argv=[shell,'-NoLogo','-NoProfile','-NonInteractive','-Command','-'] if os.name=='nt' else [shell,'-s']
    job=WindowsJob() if os.name=='nt' else None;process=None;reader=None;output=bytearray();truncated=[False]
    try:
        options={'creationflags':subprocess.CREATE_NO_WINDOW} if os.name=='nt' else {'start_new_session':True}
        process=subprocess.Popen(argv,cwd=cwd,env=environment,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,**options)
        if job:job.assign(process)
        def drain():
            try:
                while True:
                    chunk=process.stdout.read1(4096)
                    if not chunk:break
                    if background is not None:
                        background.append(chunk)
                        continue
                    room=max(0,MAX_OUTPUT-len(output));output.extend(chunk[:room])
                    if len(chunk)>room:truncated[0]=True
            finally:process.stdout.close()
        reader=threading.Thread(target=drain,daemon=True);reader.start()
        runtime.check();process.stdin.write(command.encode('utf-8')+b'\n');process.stdin.close()
        deadline=time.monotonic()+timeout_seconds if timeout_seconds else None
        if background is not None:background.started()
        stopping=None
        while process.poll() is None:
            # Cancellation and run/goal deadlines still apply to unlimited commands.
            runtime.check()
            if background is not None and background.stop_requested.is_set():
                if os.name=='nt' or background.force.is_set():raise InterruptedError()
                if stopping is None:
                    stopping=time.monotonic()+3
                    try:os.killpg(process.pid,signal.SIGTERM)
                    except ProcessLookupError:pass
                elif time.monotonic()>=stopping:raise InterruptedError()
            if deadline is not None and time.monotonic()>=deadline:raise LimitError('Shell command time limit reached')
            runtime.cancel.wait(.05)
        code=process.returncode
    finally:
        if job:job.close()
        elif process:
            try:os.killpg(process.pid,signal.SIGKILL)
            except ProcessLookupError:pass
        if process and process.poll() is None:
            try:process.kill()
            except (ProcessLookupError,PermissionError):pass
            process.wait(timeout=3)
        if reader:reader.join(timeout=3)
        elif process and process.stdout:process.stdout.close()
        if process and process.stdin and not process.stdin.closed:process.stdin.close()
    return {'exit_code':code,'output':clean_output(output),'truncated':truncated[0]}
