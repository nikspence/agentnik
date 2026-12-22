"""In-memory shell jobs owned by one open Code session."""
import threading
import time
import uuid
from subprocess import TimeoutExpired

from . import shell
from .tools import LimitError


class JobError(ValueError):
    pass


def _redact(text, secrets):
    for secret in secrets:
        text = text.replace(secret, '[redacted]')
    return text


class _Job:
    def __init__(self, command, runtime, secrets):
        self.id = uuid.uuid4().hex[:16]
        self.secrets = tuple(secret for secret in secrets if secret)
        self.command = _redact(command, self.secrets)[:200]
        self.cancel = runtime.cancel
        # Snapshot the launch budgets without retaining the model run or its
        # mutable runtime (which closes or resets at the end of a turn/step).
        self.deadline = runtime.started + runtime.limits.turn_seconds
        if runtime.external_deadline is not None:
            self.deadline = min(self.deadline, runtime.external_deadline)
        self.lock = threading.Lock()
        self.ready = threading.Event()
        self.stop_requested = threading.Event()
        self.force = threading.Event()
        self.created = time.monotonic()
        self.finished = None
        self.status = 'starting'
        self.exit_code = None
        self.output = bytearray()
        self.final_output = None
        self.total = 0

    def check(self):
        if self.cancel.is_set() or self.force.is_set() or not threading.main_thread().is_alive():
            raise InterruptedError()
        if time.monotonic() >= self.deadline:
            raise LimitError('Background job reached its run or goal deadline')

    def append(self, chunk):
        with self.lock:
            if self.finished is not None:
                return
            self.total += len(chunk)
            self.output.extend(chunk)
            del self.output[:-shell.MAX_OUTPUT]

    def started(self):
        with self.lock:
            if not self.stop_requested.is_set():
                self.status = 'running'
        self.ready.set()

    def run(self, command, cwd, environment, program, seconds):
        state, code = 'failed', None
        try:
            result = shell.execute(command, cwd, self, environment, program,
                                   timeout_seconds=seconds, background=self)
            code = result['exit_code']
            state = 'completed' if code == 0 else 'failed'
        except LimitError:
            state = 'timed_out'
        except InterruptedError:
            state = 'cancelled'
        except (OSError, ValueError, TimeoutExpired):
            # OS errors can contain sensitive paths and environment data.
            state = 'failed'
        finally:
            with self.lock:
                if self.stop_requested.is_set():
                    state = 'killed' if self.force.is_set() else 'stopped'
                self.status, self.exit_code = state, code
                self.finished = time.monotonic()
                self.final_output = _redact(shell.clean_output(self.output), self.secrets)
                self.output.clear()
                self.secrets = ()
            self.ready.set()

    def stop(self, force):
        with self.lock:
            if self.finished is None:
                if force:
                    self.force.set()
                self.stop_requested.set()
                self.status = 'killing' if self.force.is_set() else 'stopping'

    def snapshot(self, output=False):
        with self.lock:
            result = dict(job_id=self.id, status=self.status, exit_code=self.exit_code,
                          elapsed_seconds=round((self.finished or time.monotonic()) - self.created, 1),
                          output_bytes=self.total)
            result['command'] = self.command
            if output:
                text = self.final_output
                if text is None:
                    text = _redact(shell.clean_output(self.output), self.secrets)
                result.update(output=text, truncated=self.total > shell.MAX_OUTPUT)
        return result


class ShellJobs:
    """Never accept OS process IDs. Only the owning worker touches the process."""
    MAX_ACTIVE = 8
    MAX_RETAINED = 32

    def __init__(self):
        self.lock = threading.Lock()
        self.jobs = {}
        self.closed = False

    def start(self, command, cwd, runtime, environment, program, seconds, secrets):
        runtime.check()
        with self.lock:
            if self.closed:
                raise JobError('Shell session closed')
            if sum(job.finished is None for job in self.jobs.values()) >= self.MAX_ACTIVE:
                raise JobError('Too many active shell jobs. Check existing jobs before launching another.')
            if len(self.jobs) >= self.MAX_RETAINED:
                oldest = next(key for key, job in self.jobs.items() if job.finished is not None)
                del self.jobs[oldest]
            job = _Job(command, runtime, secrets)
            thread = threading.Thread(target=job.run, args=(command, cwd, environment, program, seconds),
                                      name='shell-' + job.id, daemon=False)
            thread.start()
            self.jobs[job.id] = job
        while not job.ready.wait(.05):
            runtime.check()
        return job.snapshot()

    def list(self):
        with self.lock:
            jobs = list(self.jobs.values())
        return [job.snapshot() for job in jobs]

    def get(self, job_id, action='status'):
        with self.lock:
            job = self.jobs.get(job_id)
        if job is None:
            raise JobError('Unknown shell job in this session. List jobs for current IDs.')
        if action in ('stop', 'kill'):
            job.stop(action == 'kill')
        elif action not in ('status', 'output'):
            raise JobError('Choose list, status, output, stop or kill.')
        return job.snapshot(output=action == 'output')

    def active(self):
        with self.lock:
            return any(job.finished is None for job in self.jobs.values())

    def clear(self):
        with self.lock:
            for job in self.jobs.values():
                job.stop(True)
            self.jobs.clear()

    def close(self):
        with self.lock:
            self.closed = True
            # Workers finish process-tree cleanup off the UI thread.
            for job in self.jobs.values():
                job.stop(True)
