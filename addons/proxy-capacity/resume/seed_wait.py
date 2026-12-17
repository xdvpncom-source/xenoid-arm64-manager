"""Re-read delayed Docker stop acknowledgements for an owned first-boot seed."""
import re
import time


def make_manager(base, journal, iid, *, attempts=25, sleep=time.sleep):
    class SeedWait(base):
        def _quiesce_container_safely(self, container, *, expected_container_id=None):
            cid = expected_container_id
            original = super()._quiesce_container_safely
            result = original(container, expected_container_id=cid)
            if (result.get('error') != 'container_stop_failed' or result.get('ok') is not False
                    or not isinstance(cid, str) or not re.fullmatch('[a-f0-9]{64}', cid)
                    or result.get('containerId') != cid or container.get('Id') != cid
                    or result.get('sync', {}).get('ok') is not True
                    or result.get('proxyQuarantine', {}).get('ok') is not True
                    or result.get('stop', {}).get('ok') is not False or self.context.instance_id != iid):
                return result
            # The normal shutdown can time out after sync even though the
            # Docker daemon completes it a few seconds later. Never repeat a
            # stop, change a journal or manufacture a successful result here.
            try:
                j = journal.for_manager(self)
                state = j.load()
                intent = state.get('proxyBootstrap') or {}
                if (state['instanceId'] != iid or not state['operationId']
                        or state['seedContainerId'] != cid or state['oldContainerId'] is not None
                        or state['newContainerId'] is not None or intent['phase'] != 'pending'
                        or intent['instanceId'] != iid
                        or state['phase'] not in ('seed_runtime_started', 'seed_initialized')):
                    return result
                started = container['State']['StartedAt']
                if not started or container['State']['Running'] is not True:
                    return result
                for n in range(attempts):
                    if n:
                        sleep(2)
                    row, _ = self._owned_container_record(timeout=8)
                    if (not row or row.get('Id') != cid or row['RestartCount'] != 0
                            or not self._container_has_lease_owner(row)):
                        return result
                    actual = row['State']
                    if (actual['StartedAt'] != started or actual['Error']
                            or actual['OOMKilled'] is not False or actual['Restarting'] is not False):
                        return result
                    if actual['Running'] is True and actual['Status'] == 'running':
                        continue
                    if (actual['Running'] is not False or actual['Status'] != 'exited'
                            or actual['Pid'] != 0 or not self._container_matches_lease(row)
                            or j.load() != state):
                        return result
                    # Re-check the stopped record through the standard owner,
                    # quarantine and already-stopped path under the same lock.
                    checked = original(row, expected_container_id=cid)
                    if (checked.get('ok') is True and checked.get('alreadyStopped') is True
                            and checked.get('preserved') is True and checked.get('containerId') == cid
                            and checked.get('proxyQuarantine', {}).get('ok') is True):
                        return checked
                    return result
            except (OSError, ValueError, RuntimeError, TypeError, KeyError, AttributeError):
                return result
            return result
    return SeedWait
