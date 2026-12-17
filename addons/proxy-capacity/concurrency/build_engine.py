"""Generate one pinned successor from the exact published engine."""
import hashlib
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
OLD = '6dd2758df035c657a38831a84a9a2a865d45b1288745209f246dd04cd1d7b436'
NEW = 'cc28ef990c8b7c813f28a434a7245577db882344b0a3cd469d547eb56709cd8f'


def build():
    original = subprocess.check_output(['git', '-C', str(HERE), 'show',
                                        'HEAD:nativebundle/source/scripts/xenoid-proxy-engine.py'])
    if hashlib.sha256(original).hexdigest() != OLD:
        raise ValueError('unsupported_engine')
    s = original.decode()

    def change(old, new):
        nonlocal s
        if s.count(old) != 1:
            raise ValueError('engine_callsite_changed')
        s = s.replace(old, new)

    change(s[s.index('def request_lock():'):s.index('def open_ipc_listener(')],(HERE / 'locking.py').read_text() + '\n')
    change('   if method!="daemonRequest":lock_fd=request_lock()', '''   shared=False
   if method!="daemonRequest":lock_fd,shared=request_lock(m,method)''')
    change('live(manifest);ownership=owner(manifest) if method!="daemonRequest" else None;', 'live(manifest);ownership=locked_owner(manifest,True,shared) if method!="daemonRequest" else None;')
    change('  mkdir(LOCK.parent,0o755);lock_fd=os.open(LOCK,os.O_RDWR|os.O_CREAT|os.O_CLOEXEC|os.O_NOFOLLOW,0o600);fcntl.flock(lock_fd,fcntl.LOCK_EX)', '''  lock_fd,shared=request_lock(manifest,arguments.action,timeout=None)
  if load_manifest(arguments.manifest)["manifestDigest"]!=manifest["manifestDigest"]:raise Error("manifest_digest_mismatch")''')
    change('  ownership=owner(manifest,arguments.action!="status")','  ownership=locked_owner(manifest,arguments.action!="status",shared)')
    change("def service_launch(m,o):", "def service_launch(m,o,lock_fd):")
    change("   try:serve(m,listener)","   try:os.close(lock_fd);serve(m,listener)")
    change("   os.close(lock_fd);lock_fd=-1;service_launch(manifest,ownership);","   service_launch(manifest,ownership,lock_fd);")
    compile(s,'candidate','exec')
    if hashlib.sha256(s.encode()).hexdigest() != NEW:
        raise ValueError('engine_revision_changed')
    return s.encode()
