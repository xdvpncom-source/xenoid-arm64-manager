"""Generate the v54 script list display overlay from the exact stock JS on stdin."""
import hashlib
from pathlib import Path
import sys

STOCK = 'aae19e1900b5b868067289440658526ee62d232edf1567e0a929d1b0003cf71d'
HINTS = '72691f3353b0019d6bd4f0bcc80da03afff1bf90df3b9b41b3a7bba2dd9a962c'
OVERLAY = 'ab50279ac8f5f19c22493fbb5f3f822ccefe75d86927ee1eaeb79c7e2deb6e76'


def build(source, hints):
    if hashlib.sha256(source).hexdigest() != STOCK or hashlib.sha256(hints).hexdigest() != HINTS:
        raise ValueError('unsupported panel or hints')
    script = source.decode('utf-8')
    for before, after in (
        ('  function renderAssignments() {',
         hints.decode('utf-8') + '\n  function renderAssignments() {'),
        ('    const signature = JSON.stringify(assignments);',
         '    const hints = preferenceHints(assignments, events);\n'
         '    const signature = JSON.stringify([assignments, hints]);'),
        ('const rows = assignments.map((assignment) => {',
         'const rows = assignments.map((assignment, index) => {'),
        ("      const tools = make('div', 'inline-actions');",
         "      if (hints[index]) meta.append(make('small', 'field-hint', hints[index]));\n"
         "      const tools = make('div', 'inline-actions');"),
        ("    $('script-output').textContent = '';\n    renderLogOptions();",
         "    $('script-output').textContent = '';\n    renderAssignments();\n    renderLogOptions();"),
        # Match the existing 500-event buffer on the first unfiltered page.
        ("const query = new URLSearchParams({ script_id: scriptId, limit: 150 });",
         "const limit = logCursor === null && !logKey && !logRun ? 500 : 150;\n"
         "    const query = new URLSearchParams({ script_id: scriptId, limit });"),
        ("    renderAssignments();\n    if (epoch !== logEpoch) return;\n    events = events.concat",
         "    if (epoch !== logEpoch) { renderAssignments(); return; }\n    events = events.concat"),
        ("    if (logs.events.length) renderLogs();",
         "    renderAssignments();\n    if (logs.events.length) renderLogs();"),
    ):
        if script.count(before) != 1:
            raise ValueError('unexpected render layout')
        script = script.replace(before, after)
    result = script.encode('utf-8')
    if hashlib.sha256(result).hexdigest() != OVERLAY:
        raise ValueError('unexpected overlay')
    return result


if __name__ == '__main__':
    try:
        sys.stdout.buffer.write(build(sys.stdin.buffer.read(65536),
                                      Path(__file__).with_name('panel-hints.js').read_bytes()))
    except (ValueError, OSError) as exc:
        sys.exit(str(exc))
