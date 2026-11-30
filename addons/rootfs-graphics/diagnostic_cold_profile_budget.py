"""Explicit, process-local Doctor timing policy; no installed source edits.

Only the exact native RuntimeManager.cold_profile_status call receives its
natural 30 second observation budget. The original call implementation keeps
the live observer's absolute deadline checks before and after the call.
"""
from contextlib import contextmanager
import hashlib
import math
from pathlib import Path
import threading
import time

POLICY = 'dev.xenoid.diagnostic-cold-profile-natural-budget/v1'
SOURCE_PINS = {
    'backend': 'd6d4b73cfc6fe7d010a20392ed8e6dd527470c05b33f3971e4aef5acf225bf89',
    'live_observe': 'ea927f4f8d47eed30a3dc0198feebd9a18d4c752118122c646c19195f57f4e69',
    'doctor': 'eb191893da4453b58a761634fb53632a9d6746dceafe38fdd9fb9a1731cbc218',
}
_active = threading.Lock()


def qualify_sources(backend, live_observe, doctor):
    found = {}
    for name, module in [('backend', backend), ('live_observe', live_observe), ('doctor', doctor)]:
        path = Path(module.__file__)
        raw = path.read_bytes()
        pin = hashlib.sha256(raw).hexdigest()
        if pin != SOURCE_PINS[name]:
            raise ValueError('diagnostic_budget_' + name + '_source_changed')
        found[name] = {'path': str(path), 'sha256': pin}
    return found


@contextmanager
def natural_budget(live_type, manager_type, *, clock=time.monotonic):
    """Use only inside one isolated ordinary Doctor process.

    No caller supplies a timeout override. Other methods, foreign/subclass
    lookalikes, and every acceptance predicate retain their original path.
    """
    if not _active.acquire(blocking=False):
        raise ValueError('diagnostic_budget_nested_context')
    descriptor = vars(live_type).get('_call')
    if not isinstance(descriptor, staticmethod):
        _active.release()
        raise ValueError('diagnostic_budget_call_contract_changed')
    original = descriptor.__func__
    exact_method = manager_type.cold_profile_status
    calls = []

    def call(method, budget, *args, fixed_kwargs=None):
        if (getattr(method, '__func__', None) is not exact_method
                or type(getattr(method, '__self__', None)) is not manager_type):
            return original(method, budget, *args, fixed_kwargs=fixed_kwargs)
        kwargs = dict(fixed_kwargs or {})
        if args or 'timeout' in kwargs:
            raise ValueError('diagnostic_budget_unexpected_profile_arguments')
        deadline = getattr(budget, 'deadline', None)
        if (type(deadline) not in (int, float) or not math.isfinite(deadline)):
            raise ValueError('diagnostic_budget_absolute_deadline_required')
        # This is the owner's existing maximum; no other per-call cap changes.
        budget.check()
        timeout = budget.remaining(30.0)
        if not 0 < timeout <= 30.0:
            raise ValueError('diagnostic_budget_invalid_remaining_time')
        start = clock()
        row = {'timeoutSeconds': timeout, 'globalDeadline': deadline,
               'startedAtMonotonic': start, 'ownerCalled': False}
        calls.append(row)
        kwargs['timeout'] = timeout
        try:
            row['ownerCalled'] = True
            # The exact original _call performs its existing pre/post checks.
            return original(method, budget, fixed_kwargs=kwargs)
        finally:
            row['elapsedSeconds'] = max(0.0, clock() - start)

    live_type._call = staticmethod(call)
    try:
        yield {'schema': POLICY, 'coldProfileMaximumSeconds': 30,
               'otherCallDefaultMaximumSeconds': 10,
               'ordinaryLiveDeadlineSeconds': 300, 'calls': calls,
               'acceptancePredicatesChanged': False,
               'installedSourceChanged': False}
    finally:
        live_type._call = descriptor
        _active.release()
