// Offline Angular verification harness: no npm scripts, installs, shell strings, or network.
const fs = require('node:fs');
const path = require('node:path');
const { spawnSync } = require('node:child_process');

const VALID_TEST = new Set(['["vitest","run"]', '["jest","--ci"]']);
const VALID_LINT = new Set(['["ngc","--noEmit"]', '["ng","build","--configuration=development"]']);

function normalizeRelPath(raw, inputFiles) {
  let cleaned = String(raw || '').replace(/\\/g, '/').trim();
  for (const prefix of ['/tmp/work/', '/tmp/regression/', './']) {
    if (cleaned.startsWith(prefix)) {
      cleaned = cleaned.slice(prefix.length);
    }
  }
  if (!inputFiles || inputFiles.includes(cleaned)) {
    return cleaned;
  }
  return inputFiles.find((p) => p.endsWith('.ts')) || inputFiles[0] || cleaned;
}

function walkFiles(root) {
  return fs
    .readdirSync(root, { recursive: true })
    .filter((p) => {
      const full = path.join(root, p);
      return fs.statSync(full).isFile() && !p.startsWith('node_modules/') && !p.includes('/node_modules/');
    })
    .sort();
}

function runBin(binPath, argv, cwd) {
  const res = spawnSync('/usr/local/bin/node', [binPath, ...argv], {
    cwd,
    encoding: 'utf8',
    timeout: 360000,
    maxBuffer: 400000,
    env: {
      PATH: '/opt/deps/node_modules/.bin:/usr/local/bin:/usr/bin:/bin',
      HOME: '/tmp',
      TMPDIR: '/tmp',
      NODE_PATH: '/opt/deps/node_modules',
    },
  });
  return {
    code: res.status ?? 2,
    stdout: res.stdout || '',
    summary: ((res.stdout || '') + '\n' + (res.stderr || '') + (res.error?.message || '')).slice(-12000),
  };
}

function stage(source, target) {
  fs.cpSync(source, target, { recursive: true });
  const link = path.join(target, 'node_modules');
  if (!fs.existsSync(link) && fs.existsSync('/opt/deps/node_modules')) {
    fs.symlinkSync('/opt/deps/node_modules', link);
  }
}

function resolveBin(name) {
  const candidates = [
    `/opt/deps/node_modules/${name}`,
    `/opt/deps/node_modules/.bin/${name}`,
  ];
  return candidates.find((p) => fs.existsSync(p));
}

function lint(root, lintCommand, inputFiles) {
  const issues = [];
  let summary = '';
  if (lintCommand[0] === 'ngc') {
    const bin = resolveBin('@angular/compiler-cli/bundles/src/bin/ngc.js') || resolveBin('@angular/compiler-cli/src/main.js') || '/opt/deps/node_modules/typescript/lib/tsc.js';
    const r = runBin(bin, ['--noEmit', '--pretty', 'false'], root);
    summary = r.summary;
    if (r.code !== 0) {
      const match = r.summary.match(/([^\n]+)\((\d+),(\d+)\): error (TS\d+)/);
      issues.push({
        code: match?.[4] || 'NGCFailed',
        path: normalizeRelPath(match?.[1] || '', inputFiles),
        line: Number(match?.[2] || 1),
        column: Number(match?.[3] || 1),
      });
    }
  } else {
    const ngBin = resolveBin('@angular/cli/bin/ng.js') || resolveBin('ng');
    const r = ngBin
      ? runBin(ngBin, ['build', '--configuration=development', '--output-path=/tmp/angular-dist'], root)
      : { code: 2, summary: 'Angular CLI (@angular/cli) missing in runtime' };
    summary = r.summary;
    if (r.code !== 0) {
      issues.push({
        code: 'NGBUILDFAILED',
        path: normalizeRelPath('angular.json', inputFiles),
        line: 1,
        column: 1,
      });
    }
  }
  return {
    kind: 'lint',
    status: issues.length ? 'failed' : 'passed',
    tests: null,
    summary: summary || 'Angular type/template check passed',
    issues,
  };
}

function parseTestJson(kind, code, stdout, summary) {
  try {
    const parsed = JSON.parse(stdout);
    const tests = Number(parsed.numTotalTests ?? 0);
    const failures = Number(parsed.numFailedTests ?? 0);
    const skipped = Number(parsed.numPendingTests ?? 0);
    const errors = parsed.success === false && failures === 0 ? 1 : 0;
    const modules = (parsed.testResults || [])
      .map((tr) => normalizeRelPath(tr.name))
      .filter(Boolean);
    const passed = code === 0 && tests > 0 && failures === 0 && errors === 0 && skipped === 0;
    return {
      kind,
      status: passed ? 'passed' : 'failed',
      tests,
      failures,
      errors,
      skipped,
      test_modules: modules,
      summary: summary || `${tests} Angular specs passed`,
    };
  } catch {
    return {
      kind,
      status: 'failed',
      tests: 0,
      failures: 0,
      errors: 1,
      skipped: 0,
      test_modules: [],
      summary: summary || 'Failed to parse Angular test reporter JSON output',
    };
  }
}

function runTests(root, kind, testCommand) {
  const reportFile = `/tmp/${kind}-report.json`;
  const isJest = testCommand[0] === 'jest';
  const bin = isJest ? resolveBin('jest/bin/jest.js') : resolveBin('vitest/vitest.mjs');
  if (!bin) {
    return { kind, status: 'failed', tests: 0, failures: 0, errors: 1, skipped: 0, test_modules: [], summary: 'Test runner missing in runtime' };
  }
  const args = isJest
    ? ['--ci', '--json', `--outputFile=${reportFile}`]
    : ['run', '--reporter=json', `--outputFile=${reportFile}`];
  const r = runBin(bin, args, root);
  const rawJson = fs.existsSync(reportFile) ? fs.readFileSync(reportFile, 'utf8') : r.stdout;
  return parseTestJson(kind, r.code, rawJson, r.summary);
}

try {
  const policy = JSON.parse(fs.readFileSync('/sdlc-policy.json', 'utf8'));
  if (!VALID_TEST.has(JSON.stringify(policy.test_command)) || !VALID_LINT.has(JSON.stringify(policy.lint_command))) {
    throw new Error('Unsupported Angular policy preset');
  }
  stage('/input', '/tmp/work');
  const inputFiles = walkFiles('/input');
  const check = lint('/tmp/work', policy.lint_command, inputFiles);
  if (process.argv[2] === 'format') {
    const contents = Object.fromEntries(inputFiles.map((p) => [p, fs.readFileSync('/input/' + p, 'utf8')]));
    process.stdout.write(JSON.stringify({ files: contents, issues: check.issues }));
    process.exit(check.status === 'passed' ? 0 : 1);
  }
  stage('/regression', '/tmp/regression');
  const evidence = [
    check,
    runTests('/tmp/work', 'unit_tests', policy.test_command),
    runTests('/tmp/regression', 'regression_tests', policy.test_command),
  ];
  process.stdout.write(JSON.stringify(evidence));
  process.exit(evidence.every((e) => e.status === 'passed') ? 0 : 1);
} catch (err) {
  process.stderr.write(String(err));
  process.exit(2);
}
