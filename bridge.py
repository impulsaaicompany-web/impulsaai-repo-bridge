"""Repo Bridge. Restricted, signed operations against a single working directory."""
import base64
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

MAX = 1_000_000
AUDIENCE = 'repo-bridge-v1'
ALLOWED = {'.py', '.ts', '.tsx', '.js', '.mjs', '.jsx', '.css', '.md', '.go', '.rs', '.vue', '.html'}
PRIVATE = re.compile(r'^(?:node_modules|vendor|dist|secrets?|credentials?|keys?|private|auth|config|backups?|uploads?|logs?|tokens?)(?:[._-]|$)', re.I)
TOKEN = re.compile(r'-----BEGIN [^\n]*PRIVATE KEY|(?:ghp_|sk-|github_pat_|AKIA)[A-Za-z0-9_-]{12,}|://[^/\s:@]+:[^/\s@]+@|(?:password|token|api[_-]?key|secret)\s*[\x27"]?\s*[:=]\s*[\x27"][^\x27"\n]{6,}', re.I)


def check(ok):
    if not ok:
        raise ValueError('Invalid operation')


class Bridge:
    def __init__(self, root, key, write=False):
        self.root = Path(root).resolve(strict=True)
        check(self.root != Path('/') and self.root.is_dir())
        check(isinstance(key, ec.EllipticCurvePublicKey) and key.curve.name == 'secp256r1')
        self.key, self.write, self.seen = key, write, {}

    def verify(self, raw, signature):
        sig = base64.b64decode(signature, validate=True)
        check(len(sig) == 64)
        der = utils.encode_dss_signature(int.from_bytes(sig[:32], 'big'), int.from_bytes(sig[32:], 'big'))
        self.key.verify(der, raw, ec.ECDSA(hashes.SHA256()))
        doc = json.loads(raw)
        now = time.time()
        check(doc['aud'] == AUDIENCE and abs(doc['ts'] - now) <= 60)
        self.seen = {k: v for k, v in self.seen.items() if v > now}
        nonce = doc['nonce']
        check(isinstance(nonce, str) and len(nonce) == 36 and nonce not in self.seen)
        self.seen[nonce] = now + 125
        return doc['op'], doc['args']

    @staticmethod
    def parts(path):
        check(isinstance(path, str) and 0 < len(path) < 380 and Path(path).suffix in ALLOWED)
        parts = path.split('/')
        for part in parts:
            check(re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_. -]*', part) and not PRIVATE.search(part))
        return parts

    @contextmanager
    def parent(self, path):
        parts = self.parts(path)
        flags = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
        directory = os.open(self.root, flags)
        try:
            for name in parts[:-1]:
                child = os.open(name, flags, dir_fd=directory)
                os.close(directory)
                directory = child
            yield directory, parts[-1]
        finally:
            os.close(directory)

    def git(self, *args):
        cmd = ['git', '--no-optional-locks', '-c', 'core.fsmonitor=false', *args]
        return subprocess.run(cmd, cwd=self.root, check=True, capture_output=True, timeout=5,
                              env={'PATH': '/usr/bin:/bin', 'HOME': '/nonexistent', 'GIT_CONFIG_NOSYSTEM': '1'}).stdout

    @staticmethod
    def read(directory, name):
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(name, flags, dir_fd=directory), 'rb') as file:
            st = os.fstat(file.fileno())
            check(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_size <= MAX)
            raw = file.read(MAX + 1)
        text = raw.decode('utf-8')
        check(len(raw) <= MAX and '\0' not in text and not TOKEN.search(text))
        return text, hashlib.sha256(raw).hexdigest(), st

    def run(self, op, args):
        if op == 'status':
            return {'revision': self.git('rev-parse', '--short', 'HEAD').decode().strip(), 'write': self.write}
        if op == 'files':
            paths = []
            for name in self.git('ls-files', '-z').decode(errors='replace').split('\0'):
                try:
                    self.parts(name)
                except ValueError:
                    continue
                if args.get('contains', '').casefold() in name.casefold():
                    paths.append(name)
                if len(paths) >= 100:
                    break
            return {'paths': paths}
        check(op in ('read', 'replace'))
        path = args['path']
        self.parts(path)
        check(self.git('ls-files', '-z', '--', path) == path.encode() + b'\0')
        with self.parent(path) as (directory, name):
            text, digest, st = self.read(directory, name)
            if op == 'read':
                offset = int(args.get('offset', 0))
                check(0 <= offset <= len(text))
                return {'sha256': digest, 'length': len(text), 'text': text[offset:offset+20000]}
            before, after = args['before'], args['after']
            check(self.write and digest == args['sha256'] and before and text.count(before) == 1)
            check(st.st_uid == os.geteuid() and st.st_gid in os.getgroups() + [os.getegid()])
            updated = text.replace(before, after, 1)
            check(updated and updated != text and '\0' not in updated and not TOKEN.search(updated))
            data = updated.encode()
            check(len(data) <= MAX)
            if name.endswith('.py'):
                compile(updated, path, 'exec', dont_inherit=True)
            tmp = '.repo-bridge-' + secrets.token_hex(16)
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
            try:
                with os.fdopen(fd, 'wb') as out:
                    out.write(data)
                    out.flush()
                    os.fchown(fd, -1, st.st_gid)
                    os.fchmod(fd, st.st_mode & 0o777)
                    os.fsync(fd)
                check(self.read(directory, name)[1] == digest)
                os.replace(tmp, name, src_dir_fd=directory, dst_dir_fd=directory)
                os.fsync(directory)
            finally:
                try:
                    os.unlink(tmp, dir_fd=directory)
                except FileNotFoundError:
                    pass
            return {'sha256': hashlib.sha256(data).hexdigest(), 'deployed': False}


class Endpoint(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        try:
            size = int(self.headers['Content-Length'])
            check(self.path == '/repo-bridge/v1' and 0 < size <= 120000)
            operation, args = self.server.bridge.verify(self.rfile.read(size), self.headers['X-Bridge-Signature'])
        except Exception:
            return self.respond(403, {'error': 'Unauthorized'})
        try:
            result = self.server.bridge.run(operation, args)
        except Exception:
            return self.respond(422, {'error': 'Check path, permissions, version and replacement'})
        self.respond(200, result)

    def respond(self, status, result):
        body = json.dumps(result).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == '__main__':
    check(os.geteuid() != 0)
    public = serialization.load_pem_public_key(Path(os.environ['BRIDGE_PUBLIC_KEY']).read_bytes())
    bridge = Bridge(os.environ['BRIDGE_ROOT'], public, os.environ.get('BRIDGE_WRITE') == 'yes')
    with HTTPServer(('127.0.0.1', int(os.getenv('BRIDGE_PORT', '8816'))), Endpoint) as server:
        server.bridge = bridge
        server.serve_forever()
