"""Seal or restore a controller-only release. Keys never go to GitHub or workers."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import urllib.request

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

FILES = {
    'central.pack': (8476064, '6d9219477df9a15d4ed0560a82a47b3719f9a794ac76b34b6121d4496e78fdf5'),
    'cargo-ndk': (2245896, '56f046d41f09098e41257d70813fdd0e9f561833bc69675eeade9d0257389196'),
}
TAG = 'android13-arm64-prebuilt-' + FILES['central.pack'][1][:12]
URL = 'https://github.com/xdvpncom-source/xenoid-arm64-manager/releases/download/' + TAG
MAGIC = b'Xenoid ARM64 cache v1\n'


def require(test, error):
    if not test:
        raise ValueError(error)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path, limit, private=False):
    st = path.lstat()
    require(stat.S_ISREG(st.st_mode) and not st.st_mode & (0o077 if private else 0o022)
            and st.st_uid == os.geteuid() and st.st_nlink == 1 and st.st_size <= limit
            and path.resolve(strict=True) == path, 'unsafe_file')
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as f:
        require(os.path.samestat(st, os.fstat(f.fileno())), 'file_changed')
        data = f.read(limit + 1)
    require(len(data) == st.st_size, 'size_changed')
    return data


def write(path, data, mode=0o600):
    if os.path.lexists(path):
        require(read(path, len(data), mode == 0o600) == data, 'conflicting_file')
        return
    with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fchmod(tmp.fileno(), mode)
        os.fsync(tmp.fileno())
        os.link(tmp.name, path)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def seal(key, name, data):
    nonce = os.urandom(12)
    return MAGIC + nonce + AESGCM(key).encrypt(nonce, data, MAGIC + name.encode())


def unseal(key, name, blob):
    require(blob.startswith(MAGIC), 'bad_format')
    raw = blob[len(MAGIC):]
    data = AESGCM(key).decrypt(raw[:12], raw[12:], MAGIC + name.encode())
    require((len(data), digest(data)) == FILES[name], 'wrong_content')
    return data


def fetch(asset, size):
    def trusted(url):
        parts = urllib.parse.urlsplit(url)
        return parts.scheme == 'https' and parts.netloc in {
            'github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com'}

    class Redirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            require(trusted(newurl), 'untrusted_redirect')
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), Redirect())
    with opener.open(URL + '/' + asset, timeout=90) as r:
        require(r.status == 200 and trusted(r.geturl()), 'wrong_origin')
        return r.read(size + 1)


def run(action, directory, keyfile):
    for folder in (directory, keyfile.parent):
        st = folder.lstat()
        require(folder.resolve(strict=True) == folder and stat.S_ISDIR(st.st_mode)
                and st.st_uid == os.geteuid() and not st.st_mode & 0o022, 'unsafe_directory')
    if action == 'seal' and not os.path.lexists(keyfile):
        write(keyfile, AESGCM.generate_key(bit_length=256))
    key = read(keyfile, 32, True)
    require(len(key) == 32, 'invalid_release_key')
    verified = {}
    transferred = 0
    receipts = {}
    for name, (size, pin) in FILES.items():
        dest = directory / name
        asset = name + '.aesgcm'
        sealed = directory / asset
        limit = len(MAGIC) + 12 + size + 16
        if action == 'seal':
            raw = read(dest, size)
            require((len(raw), digest(raw)) == (size, pin), 'unrecognized_input')
            if not os.path.lexists(sealed):
                write(sealed, seal(key, name, raw))
        elif action == 'fetch' and os.path.lexists(dest):
            raw = read(dest, size)
            require((len(raw), digest(raw)) == (size, pin), 'changed_local_cache')
            receipts[name] = pin
            continue
        if action == 'fetch' and not os.path.lexists(sealed):
            blob = fetch(asset, limit)
            transferred += len(blob)
        else:
            blob = read(sealed, limit)
        verified[name] = unseal(key, name, blob)
        receipts[asset] = digest(blob)
    if action in ('fetch', 'open'):
        for name, data in verified.items():
            write(directory / name, data, 0o640)
    return dict(ok=True, tag=TAG, downloaded=transferred, sha256=receipts)


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('action', choices=('seal', 'open', 'fetch'))
    parser.add_argument('directory', type=Path)
    parser.add_argument('--key', required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.action, args.directory.absolute(), args.key.absolute()), sort_keys=True))
