"""Run with python3 -B -m unittest -v test_bridge. No production data or network."""
import base64
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from bridge import Bridge


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.bridge = Bridge(root, self.key.public_key())
        self.path = root / 'demo.py'
        self.path.write_text('answer = 40\n')
        (root / 'link.py').symlink_to(self.path)
        (root / 'secret.py').write_text('reserved = True')
        (root / 'nested').mkdir()
        (root / 'nested' / 'demo.py').write_text('answer = 41\n')
        for cmd in (['init', '-q'], ['add', '.']):
            subprocess.run(['git', *cmd], cwd=root, check=True)

    def test_read_and_write(self):
        b = self.bridge
        self.assertEqual(b.run('files', {'contains': 'demo'})['paths'], ['demo.py','nested/demo.py'])
        args = {'path': 'demo.py'}
        data = b.run('read', args)
        args.update(sha256=data['sha256'], before='40', after='42')
        with self.assertRaises(ValueError):
            b.run('replace', args)
        b.write = True
        with self.assertRaises(SyntaxError):
            b.run('replace', {**args, 'after': '('})
        self.assertFalse(b.run('replace', args)['deployed'])
        self.assertEqual(self.path.read_text(), 'answer = 42\n')
        with self.assertRaises(ValueError):
            b.run('replace', args)
        self.assertFalse(list(self.path.parent.glob('.repo-bridge-*')))

    def test_restrictions(self):
        for name in ('.env', '../demo.py', '/etc/passwd', 'link.py', 'secret.py', '.git/config', 'unknown.py'):
            with self.subTest(path=name), self.assertRaises((OSError, ValueError)):
                self.bridge.run('read', {'path': name})
        with self.assertRaises(ValueError):
            self.bridge.run('shell', {})

    def test_site_signature(self):
        # Generate an ephemeral key, give it to the local JS process over stdin only.
        private = self.key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption())
        js = """
        import worker from './worker.mjs'
        import {readFileSync} from 'node:fs'
        import assert from 'node:assert/strict'
        const env={BRIDGE_OWNER_ID:'owner', BRIDGE_URL:'https://example.org/repo-bridge/v1',
                   BRIDGE_SIGNING_KEY:readFileSync(0).toString('base64')}
        const req=id=>new Request('https://local.invalid/mcp',{method:'POST',
          headers:{'content-type':'application/json','oai-authenticated-user-id':id},
          body:JSON.stringify({id:1,jsonrpc:'2.0',method:'tools/call',
             params:{name:'repo_read',arguments:{path:'demo.py'}}})})
        const denied=await (await worker.fetch(req('visitor'),env)).json()
        assert.equal(denied.error.code,-32001)
        globalThis.fetch=async(url,opts)=>{
           process.stdout.write(JSON.stringify([new TextDecoder().decode(opts.body),opts.headers['X-Bridge-Signature']]))
           return Response.json({})
        }
        await worker.fetch(req('owner'),env)
        """
        res = subprocess.run(['node', '--input-type=module', '-e', js], input=private,
                             cwd=Path(__file__).resolve().parent, capture_output=True, check=True)
        raw, sig = json.loads(res.stdout)
        with self.assertRaises(InvalidSignature):
            self.bridge.verify(raw.encode()+b' ', sig)
        op, args = self.bridge.verify(raw.encode(), sig)
        self.assertEqual(self.bridge.run(op, args)['text'], 'answer = 40\n')
        with self.assertRaises(ValueError):
            self.bridge.verify(raw.encode(), sig)


if __name__ == '__main__':
    unittest.main()
