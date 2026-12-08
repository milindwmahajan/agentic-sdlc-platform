"""Real offline Node/TypeScript verification; no model or GitHub calls."""

import json
import subprocess

from sdlc_platform.live.sandbox import CodeCheckError, verify
from sdlc_platform.repositories.context import scope


def runtime():
    return subprocess.check_output(
        ["docker", "image", "inspect", "sdlc-node-runtime:local", "--format", "{{.Id}}"], text=True
    ).strip()


def fixture():
    return {
        "package.json": '{"name":"portable-fixture","type":"module"}',
        "tsconfig.json": '{"compilerOptions":{"target":"ES2022","module":"NodeNext","moduleResolution":"NodeNext","strict":true,"noEmit":true},"include":["src/math.ts"]}',
        "src/math.ts": "export function add(a: number, b: number): number { return a + b; }\n",
        "src/math.test.ts": "import {test} from 'node:test';\nimport assert from 'node:assert/strict';\nimport {add} from './math.ts';\ntest('adds numbers',()=>assert.equal(add(2,3),5));\n",
        "tests/isolation.test.js": """import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import net from 'node:net';
test('isolated runtime',async()=>{
 assert.equal(process.getuid(),10001);
 assert.equal(Object.keys(process.env).some(k=>/TOKEN|API_KEY|DATABASE_URL/.test(k)),false);
 assert.equal(fs.existsSync('/var/run/docker.sock'),false);
 assert.throws(()=>fs.writeFileSync('/forbidden','no'));
 await new Promise((resolve,reject)=>{const socket=net.connect({host:'1.1.1.1',port:443});socket.setTimeout(500);socket.once('connect',()=>{socket.destroy();reject(new Error('Network unexpectedly available'));});socket.once('error',()=>resolve());socket.once('timeout',()=>{socket.destroy();resolve();});});
});
""",
    }


def profile():
    return {
        "id": "node-typescript",
        "stack_adapter": "node-typescript",
        "repository": "fixture/node",
        "sandbox_image": runtime(),
        "baseline_tests": 1,
        "test_command": ["node", "--test"],
        "lint_command": ["node", "--check"],
    }


def containers():
    return subprocess.check_output(
        ["docker", "ps", "-aq", "--filter", "label=sdlc.sandbox=true"], text=True
    ).strip()


def main():
    before = containers()
    files = fixture()
    with scope(profile()):
        good = verify(files, files, "a" * 40)
        assert all(e["status"] == "passed" for e in good), good
        assert "src/math.test.ts" in good[1]["test_modules"], good
        print("PASS Node/TypeScript native tests, co-located discovery, offline non-root/no-secret isolation")
        assert verify(files, files, "a" * 40, normalize=True) == files
        broken = {**files, "src/math.ts": "export function add(a: number,b: number): number { return 0; }"}
        bad = verify(broken, files, "b" * 40)
        assert all(e["status"] == "failed" for e in bad if e["kind"].endswith("tests")), bad
        print("PASS Node failure and immutable co-located baseline regression checks")
        skipped = {
            **files,
            "tests/skipped.test.js": "import {test} from 'node:test'; test.skip('not verified',()=>{});",
        }
        assert (
            next(e for e in verify(skipped, files, "c" * 40) if e["kind"] == "unit_tests")["status"]
            == "failed"
        )
        empty = {"package.json": files["package.json"], "tests/empty.test.js": "// no tests"}
        assert (
            next(e for e in verify(empty, empty, "d" * 40) if e["kind"] == "unit_tests")["status"] == "failed"
        )
        print("PASS Node skipped and empty tests fail closed")
        invalid = {**files, "src/math.ts": "export function add( {"}
        try:
            verify(invalid, files, "e" * 40, normalize=True)
        except CodeCheckError as exc:
            assert exc.issues and exc.issues[0]["code"] == "NODE-SYNTAX"
        else:
            raise AssertionError("Invalid syntax accepted")
    with scope({**profile(), "lint_command": ["tsc", "--noEmit"]}):
        typed = verify(files, files, "f" * 40)
        assert typed[0]["status"] == "passed", typed
        invalid = {
            **files,
            "src/math.ts": "export function add(a: number,b: number): number { return 'wrong'; }",
        }
        assert verify(invalid, files, "0" * 40)[0]["status"] == "failed"
    assert before == containers(), "Disposable sandbox container leaked"
    print("PASS TypeScript type checking, syntax rejection and deterministic container cleanup")
    print(json.dumps(good))


if __name__ == "__main__":
    main()
