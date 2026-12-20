'use strict';

const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const fs = require('node:fs');
const os = require('node:os');
const test = require('node:test');

const path = require('node:path');

const nodePath = path;
const nodePathJoin = path.join;

const { main, runners, findExecutable, signalPlan, HINT, NOT_FOUND, NOT_RUNNABLE } = require('../lib/launcher.js');

const POSIX_HOST = {
  platform: 'linux',
  pathModule: path.posix,
  cwd: '/work/project',
  env: { PATH: '/usr/local/bin:/usr/bin' },
  isExecutable: (file) => file === '/usr/bin/uvx',
  realpath: (value) => value,
};

class FakeChild extends EventEmitter {
  constructor() {
    super();
    this.killed = [];
  }

  kill(signal) {
    this.killed.push(signal);
  }
}

class FakeProcess extends EventEmitter {
  constructor() {
    super();
    this.pid = 4242;
    this.exits = [];
    this.kills = [];
  }

  exit(code) {
    this.exits.push(code);
  }

  kill(pid, signal) {
    this.kills.push([pid, signal]);
  }
}

const WINDOWS = {
  platform: 'win32',
  pathModule: path.win32,
  cwd: 'C:\\Users\\reviewer\\project',
  realpath: (value) => value,
};

function setup(behaviour, host = POSIX_HOST) {
  const calls = [];
  const proc = new FakeProcess();
  const lines = [];
  const spawnFn = (command, args, options) => {
    calls.push({ command, args, options });
    return behaviour(command, calls.length);
  };
  const stderr = { write: (text) => lines.push(text) };
  return { calls, proc, lines, spawnFn, stderr, ...host };
}

function enoent() {
  const error = new Error('spawn ENOENT');
  error.code = 'ENOENT';
  return error;
}

function exitsWith(code, signal = null) {
  const child = new FakeChild();
  setImmediate(() => child.emit('exit', code, signal));
  return child;
}

test('runs the exact version through uvx with the arguments untouched', async () => {
  const env = setup(() => exitsWith(0));
  const args = ['search', 'two words', '--flag=$(x)', '', '*'];
  await main({ version: '9.8.7', args, ...env });
  assert.equal(env.calls.length, 1);
  assert.equal(env.calls[0].command, '/usr/bin/uvx');
  assert.deepEqual(env.calls[0].args, ['--isolated', '--python', '3.13', 'getbrolls==9.8.7', ...args]);
  assert.equal(env.calls[0].options.shell, false);
  assert.equal(env.calls[0].options.stdio, 'inherit');
  assert.deepEqual(env.proc.exits, [0]);
});

test('never starts anything but uvx, and nothing at all when uvx is not on the PATH', async () => {
  const env = setup(
    () => exitsWith(0),
    { ...POSIX_HOST, isExecutable: (file) => file.endsWith('/pipx') },
  );
  await main({ version: '1.2.3', args: ['doctor'], ...env });
  assert.deepEqual(env.calls, []);
  assert.deepEqual(env.proc.exits, [NOT_FOUND]);
  assert.deepEqual(env.lines, [HINT]);
});

test('treats an asynchronous ENOENT like a missing executable', async () => {
  const env = setup(() => {
    const child = new FakeChild();
    setImmediate(() => child.emit('error', enoent()));
    return child;
  });
  await main({ version: '1.2.3', args: [], ...env });
  assert.deepEqual(env.proc.exits, [NOT_FOUND]);
  assert.deepEqual(env.lines, [HINT]);
});

test('prints how to install uv and exits non-zero when uvx does not exist', async () => {
  const env = setup(() => {
    throw enoent();
  });
  await main({ version: '1.2.3', args: [], ...env });
  assert.deepEqual(env.proc.exits, [NOT_FOUND]);
  assert.deepEqual(env.lines, [HINT]);
  assert.match(HINT, /brew install uv/);
  assert.match(HINT, /winget install --id=astral-sh\.uv -e/);
  assert.match(HINT, /astral\.sh\/uv\/install\.sh/);
  assert.match(HINT, /pipx install getbrolls/);
});

test('never falls back after the first runner ran and failed', async () => {
  const env = setup(() => exitsWith(4));
  await main({ version: '1.2.3', args: [], ...env });
  assert.equal(env.calls.length, 1);
  assert.deepEqual(env.proc.exits, [4]);
});

test('reports a runner that exists but cannot start', async () => {
  const env = setup(() => {
    const error = new Error('spawn EACCES');
    error.code = 'EACCES';
    throw error;
  });
  await main({ version: '1.2.3', args: [], ...env });
  assert.equal(env.calls.length, 1);
  assert.deepEqual(env.proc.exits, [NOT_RUNNABLE]);
  assert.match(env.lines.join(''), /could not start \/usr\/bin\/uvx: spawn EACCES/);
});

test('a uvx that exists but is not executable ends with 126 and says so, without starting anything', async () => {
  const env = setup(() => exitsWith(0), {
    ...POSIX_HOST,
    isFile: (file) => file === '/usr/local/bin/uvx',
    isExecutable: () => false,
  });
  await main({ version: '1.2.3', args: [], ...env });
  assert.deepEqual(env.calls, []);
  assert.deepEqual(env.proc.exits, [NOT_RUNNABLE]);
  const text = env.lines.join('');
  assert.match(text, /\/usr\/local\/bin\/uvx is not executable/);
  assert.doesNotMatch(text, /brew install uv/);
});

test('an executable uvx later on the PATH wins over an earlier one that is not executable', async () => {
  const env = setup(() => exitsWith(0), {
    ...POSIX_HOST,
    isFile: (file) => file === '/usr/local/bin/uvx' || file === '/usr/bin/uvx',
    isExecutable: (file) => file === '/usr/bin/uvx',
  });
  await main({ version: '1.2.3', args: [], ...env });
  assert.equal(env.calls[0].command, '/usr/bin/uvx');
  assert.deepEqual(env.proc.exits, [0]);
});

async function signalled(host, signals) {
  const child = new FakeChild();
  const env = setup(() => child, host);
  const done = main({ version: '1.2.3', args: [], ...env });
  const listening = signals.filter((signal) => env.proc.listenerCount(signal) === 1);
  for (const signal of signals) {
    env.proc.emit(signal);
  }
  child.emit('exit', 0, null);
  await done;
  const left = signals.filter((signal) => env.proc.listenerCount(signal) !== 0);
  return { killed: child.killed, listening, left };
}

test('with a terminal the group already delivers SIGINT, SIGQUIT and SIGHUP: wait, do not forward; SIGTERM is forwarded', async () => {
  const result = await signalled({ ...POSIX_HOST, terminal: true }, ['SIGINT', 'SIGQUIT', 'SIGHUP', 'SIGTERM']);
  assert.deepEqual(result.listening, ['SIGINT', 'SIGQUIT', 'SIGHUP', 'SIGTERM']);
  assert.deepEqual(result.killed, ['SIGTERM']);
  assert.deepEqual(result.left, []);
});

test('without a terminal every signal is forwarded once', async () => {
  const result = await signalled({ ...POSIX_HOST, terminal: false }, ['SIGINT', 'SIGQUIT', 'SIGHUP', 'SIGTERM']);
  assert.deepEqual(result.killed, ['SIGINT', 'SIGQUIT', 'SIGHUP', 'SIGTERM']);
  assert.deepEqual(result.left, []);
});

test('Windows never kills the child on SIGINT or SIGBREAK, with or without a terminal', async () => {
  for (const terminal of [true, false]) {
    const result = await signalled({ ...WINDOWS, env: { PATH: 'C:\\Tools' }, isExecutable: () => true, terminal }, [
      'SIGINT',
      'SIGBREAK',
      'SIGHUP',
    ]);
    assert.deepEqual(result.listening, ['SIGINT', 'SIGBREAK', 'SIGHUP']);
    assert.deepEqual(result.killed, []);
    assert.deepEqual(result.left, []);
  }
});

test('the plan is decided by platform and terminal only', () => {
  assert.deepEqual(signalPlan({ platform: 'darwin', terminal: true }), {
    SIGINT: 'wait',
    SIGQUIT: 'wait',
    SIGHUP: 'wait',
    SIGTERM: 'forward',
  });
  assert.deepEqual(signalPlan({ platform: 'win32', terminal: false }), {
    SIGINT: 'wait',
    SIGBREAK: 'wait',
    SIGHUP: 'wait',
  });
});

test('ends with the same signal the child died from', async () => {
  const env = setup(() => exitsWith(null, 'SIGTERM'));
  await main({ version: '1.2.3', args: [], ...env });
  assert.deepEqual(env.proc.kills, [[4242, 'SIGTERM']]);
  assert.deepEqual(env.proc.exits, [143]);
});

test('the only runner is uvx, pinned to the version', () => {
  const list = runners('2.6.4', ['x']);
  assert.equal(list.length, 1);
  assert.equal(list[0].command, 'uvx');
  assert.deepEqual(list[0].args, ['--isolated', '--python', '3.13', 'getbrolls==2.6.4', 'x']);
});


test('Windows: only uvx.exe is looked up, in absolute PATH entries, never in the current directory', () => {
  const seen = [];
  const found = findExecutable('uvx', {
    ...WINDOWS,
    env: { Path: ';.;bin;C:\\Users\\reviewer\\project;"C:\\Users\\reviewer\\PROJECT\\";C:\\Tools;D:' },
    isExecutable: (file) => {
      seen.push(file);
      return file === 'C:\\Tools\\uvx.exe';
    },
  });
  assert.equal(found, 'C:\\Tools\\uvx.exe');
  assert.deepEqual(seen, ['C:\\Tools\\uvx.exe']);
});

test('Windows: a PATH holding only the current directory finds nothing', () => {
  const found = findExecutable('uvx', {
    ...WINDOWS,
    env: { PATH: '.;C:\\Users\\reviewer\\project\\' },
    isExecutable: () => true,
  });
  assert.equal(found, null);
});

test('POSIX: empty, relative and current-directory entries are skipped, the first absolute hit wins', () => {
  const seen = [];
  const found = findExecutable('uvx', {
    ...POSIX_HOST,
    env: { PATH: ':.:bin:../x:/work/project:/work/project/:/opt/uv/bin:/usr/bin' },
    isExecutable: (file) => {
      seen.push(file);
      return file.startsWith('/opt/uv') || file === '/usr/bin/uvx';
    },
  });
  assert.equal(found, '/opt/uv/bin/uvx');
  assert.deepEqual(seen, ['/opt/uv/bin/uvx']);
});

test('without a PATH nothing is found', () => {
  assert.equal(findExecutable('uvx', { ...POSIX_HOST, env: {}, isExecutable: () => true }), null);
});

test('Windows: the absolute uvx.exe is spawned without a shell', async () => {
  const env = setup(() => exitsWith(0), {
    ...WINDOWS,
    env: { PATH: 'C:\\Tools' },
    isExecutable: (file) => file === 'C:\\Tools\\uvx.exe',
  });
  await main({ version: '1.2.3', args: ['doctor'], ...env });
  assert.equal(env.calls[0].command, 'C:\\Tools\\uvx.exe');
  assert.equal(env.calls[0].options.shell, false);
});

test('node_modules/.bin entries are skipped, whether lexical or reached through a link', () => {
  const seen = [];
  const found = findExecutable('uvx', {
    ...POSIX_HOST,
    env: { PATH: '/work/project/node_modules/.bin:/work/node_modules/.bin:/link/bin:/usr/bin' },
    realpath: (value) => (value === '/link/bin' ? '/work/other/node_modules/.bin' : value),
    isExecutable: (file) => {
      seen.push(file);
      return true;
    },
  });
  assert.equal(found, '/usr/bin/uvx');
  assert.deepEqual(seen, ['/usr/bin/uvx']);
});

test('a PATH entry that is the current directory through a link is skipped', () => {
  const found = findExecutable('uvx', {
    ...POSIX_HOST,
    env: { PATH: '/shortcut:/usr/bin' },
    realpath: (value) => (value === '/shortcut' ? '/work/project' : value),
    isExecutable: () => true,
  });
  assert.equal(found, '/usr/bin/uvx');
});

test('a link into a project folder whose name starts with two dots is inside the project and skipped', () => {
  const found = findExecutable('uvx', {
    ...POSIX_HOST,
    env: { PATH: '/opt/link:/usr/bin' },
    realpath: (value) => (value === '/opt/link/uvx' ? '/work/project/..tools/uvx' : value),
    isExecutable: () => true,
  });
  assert.equal(found, '/usr/bin/uvx');
});

test('Windows: a link into a project folder whose name starts with two dots is skipped', () => {
  const found = findExecutable('uvx', {
    ...WINDOWS,
    env: { PATH: 'C:\\Links;C:\\Tools' },
    realpath: (value) => (value === 'C:\\Links\\uvx.exe' ? 'C:\\Users\\reviewer\\project\\..tools\\uvx.exe' : value),
    isExecutable: () => true,
  });
  assert.equal(found, 'C:\\Tools\\uvx.exe');
});

test('a project subfolder on the PATH whose uvx links to the project root is skipped', () => {
  for (const entry of ['/work/project/..tools', '/work/project/bin']) {
    const found = findExecutable('uvx', {
      ...POSIX_HOST,
      env: { PATH: `${entry}:/usr/bin` },
      realpath: (value) => (value === `${entry}/uvx` ? '/work/project/uvx' : value),
      isExecutable: () => true,
    });
    assert.equal(found, '/usr/bin/uvx', entry);
  }
});

test('Windows: a project subfolder on the PATH whose uvx.exe links to the project root is skipped', () => {
  const found = findExecutable('uvx', {
    ...WINDOWS,
    env: { PATH: 'C:\\Users\\reviewer\\project\\..tools;C:\\Tools' },
    realpath: (value) =>
      value === 'C:\\Users\\reviewer\\project\\..tools\\uvx.exe' ? 'C:\\Users\\reviewer\\Project\\uvx.exe' : value,
    isExecutable: () => true,
  });
  assert.equal(found, 'C:\\Tools\\uvx.exe');
});

test('a project subfolder such as .venv/bin listed on the PATH is still selected', () => {
  const found = findExecutable('uvx', {
    ...POSIX_HOST,
    env: { PATH: '/work/project/.venv/bin:/usr/bin' },
    isExecutable: () => true,
  });
  assert.equal(found, '/work/project/.venv/bin/uvx');
  const windows = findExecutable('uvx', {
    ...WINDOWS,
    env: { PATH: 'C:\\Users\\reviewer\\project\\.venv\\Scripts;C:\\Tools' },
    isExecutable: () => true,
  });
  assert.equal(windows, 'C:\\Users\\reviewer\\project\\.venv\\Scripts\\uvx.exe');
});

test('a link to a sibling folder of the project is outside it and still selected', () => {
  const found = findExecutable('uvx', {
    ...POSIX_HOST,
    env: { PATH: '/opt/link:/usr/bin' },
    realpath: (value) => (value === '/opt/link/uvx' ? '/work/tools/uvx' : value),
    isExecutable: () => true,
  });
  assert.equal(found, '/opt/link/uvx');
});

test('Windows: a rooted PATH entry without a drive is skipped (it depends on the current drive)', () => {
  const seen = [];
  const found = findExecutable('uvx', {
    ...WINDOWS,
    env: { PATH: '\\Tools;/Tools;C:\\Good' },
    isExecutable: (file) => {
      seen.push(file);
      return true;
    },
  });
  assert.equal(found, 'C:\\Good\\uvx.exe');
  assert.deepEqual(seen, ['C:\\Good\\uvx.exe']);
});

test('Windows: drive-qualified and UNC PATH entries are accepted', () => {
  for (const [entry, expected] of [
    ['C:\\Tools', 'C:\\Tools\\uvx.exe'],
    ['d:/uv/bin', 'd:\\uv\\bin\\uvx.exe'],
    ['\\\\server\\share\\bin', '\\\\server\\share\\bin\\uvx.exe'],
  ]) {
    const found = findExecutable('uvx', { ...WINDOWS, env: { PATH: entry }, isExecutable: () => true });
    assert.equal(found, expected, entry);
  }
});

test('Windows: a quoted directory, even one holding a semicolon, is selected', () => {
  const found = findExecutable('uvx', {
    ...WINDOWS,
    env: { PATH: '"C:\\Tools;uv\\bin";C:\\Other' },
    isExecutable: (file) => file === 'C:\\Tools;uv\\bin\\uvx.exe' || file === 'C:\\Other\\uvx.exe',
  });
  assert.equal(found, 'C:\\Tools;uv\\bin\\uvx.exe');
});

test('Windows: a node_modules\\.bin entry is skipped', () => {
  const found = findExecutable('uvx', {
    ...WINDOWS,
    env: { PATH: 'C:\\Users\\reviewer\\app\\Node_Modules\\.bin;C:\\Tools' },
    isExecutable: () => true,
  });
  assert.equal(found, 'C:\\Tools\\uvx.exe');
});

test('POSIX files: the execute bit and symlinked targets decide', { skip: process.platform === 'win32' }, async () => {
  const root = fs.mkdtempSync(nodePathJoin(os.tmpdir(), 'gb-find-'));
  try {
    const make = (dir, mode) => {
      fs.mkdirSync(dir, { recursive: true });
      const file = nodePathJoin(dir, 'uvx');
      fs.writeFileSync(file, '#!/bin/sh\n');
      fs.chmodSync(file, mode);
      return file;
    };
    const work = fs.realpathSync(fs.mkdtempSync(nodePathJoin(root, 'w-')));
    const plain = make(nodePathJoin(root, 'plain'), 0o644);
    const good = make(nodePathJoin(root, 'good'), 0o755);
    const local = make(nodePathJoin(work, 'node_modules', '.bin'), 0o755);
    const planted = make(nodePathJoin(work, 'planted'), 0o755);
    fs.mkdirSync(nodePathJoin(root, 'links', 'a'), { recursive: true });
    fs.mkdirSync(nodePathJoin(root, 'links', 'b'), { recursive: true });
    fs.symlinkSync(local, nodePathJoin(root, 'links', 'a', 'uvx'));
    fs.symlinkSync(planted, nodePathJoin(root, 'links', 'b', 'uvx'));
    const dirs = (list) => list.map((dir) => nodePathJoin(root, dir)).join(nodePath.delimiter);
    const find = (list) => findExecutable('uvx', { env: { PATH: dirs(list) }, cwd: work });
    assert.equal(find(['plain']), null);
    const proc = new FakeProcess();
    const lines = [];
    const spawned = [];
    await main({
      version: '1.2.3',
      args: [],
      proc,
      stderr: { write: (text) => lines.push(text) },
      spawnFn: (command) => spawned.push(command),
      env: { PATH: dirs(['plain']) },
      cwd: work,
    });
    assert.deepEqual(spawned, []);
    assert.deepEqual(proc.exits, [NOT_RUNNABLE]);
    assert.match(lines.join(''), new RegExp(`${plain.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')} is not executable`));
    assert.equal(find(['plain', 'good']), good);
    assert.equal(find(['links/a', 'good']), good);
    assert.equal(find(['links/b', 'good']), good);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('a PATH entry with a .. component is skipped, even when the folder it collapses to holds uvx', () => {
  const seen = [];
  const found = findExecutable('uvx', {
    ...POSIX_HOST,
    env: { PATH: '/opt/missing/../bin:/opt/bin/..:/usr/bin' },
    isExecutable: (file) => {
      seen.push(file);
      return true;
    },
  });
  assert.equal(found, '/usr/bin/uvx');
  assert.deepEqual(seen, ['/usr/bin/uvx']);
  const windows = findExecutable('uvx', {
    ...WINDOWS,
    env: { PATH: 'C:\\Missing\\..\\Tools;D:\\Tools' },
    isExecutable: () => true,
  });
  assert.equal(windows, 'D:\\Tools\\uvx.exe');
});

test('a uvx whose real path cannot be resolved is skipped instead of compared by its spelling', () => {
  const found = findExecutable('uvx', {
    ...POSIX_HOST,
    env: { PATH: '/opt/odd:/usr/bin' },
    realpath: (value) => {
      if (value === '/opt/odd/uvx') {
        throw Object.assign(new Error('EACCES'), { code: 'EACCES' });
      }
      return value;
    },
    isExecutable: () => true,
  });
  assert.equal(found, '/usr/bin/uvx');
});

test('POSIX files: a .. entry through a missing folder is not followed', { skip: process.platform === 'win32' }, () => {
  const root = fs.realpathSync.native(fs.mkdtempSync(nodePathJoin(os.tmpdir(), 'gb-dots-')));
  try {
    for (const dir of ['good', 'other']) {
      fs.mkdirSync(nodePathJoin(root, dir));
      fs.writeFileSync(nodePathJoin(root, dir, 'uvx'), '#!/bin/sh\n');
      fs.chmodSync(nodePathJoin(root, dir, 'uvx'), 0o755);
    }
    const work = fs.mkdtempSync(nodePathJoin(root, 'w-'));
    const entry = [nodePathJoin(root, 'missing'), '..', 'good'].join('/');
    const found = findExecutable('uvx', { env: { PATH: [entry, nodePathJoin(root, 'other')].join(':') }, cwd: work });
    assert.equal(found, nodePathJoin(root, 'other', 'uvx'));
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

/** Whether `dir` sits on a volume that treats `name` and `NAME` as the same entry. */
function caseInsensitive(dir) {
  const probe = nodePathJoin(dir, 'CaseProbe');
  fs.mkdirSync(probe);
  try {
    const upper = nodePathJoin(dir, 'CASEPROBE');
    return fs.existsSync(upper) && fs.statSync(upper).ino === fs.statSync(probe).ino;
  } finally {
    fs.rmdirSync(probe);
  }
}

test(
  'case-insensitive volume: the current directory and node_modules/.bin spelled in another case are still skipped',
  { skip: process.platform === 'win32' },
  (t) => {
    const root = fs.realpathSync.native(fs.mkdtempSync(nodePathJoin(os.tmpdir(), 'gb-case-')));
    try {
      if (!caseInsensitive(root)) {
        t.skip('the temporary folder is on a case-sensitive volume');
        return;
      }
      const make = (dir) => {
        fs.mkdirSync(dir, { recursive: true });
        fs.writeFileSync(nodePathJoin(dir, 'uvx'), '#!/bin/sh\n');
        fs.chmodSync(nodePathJoin(dir, 'uvx'), 0o755);
      };
      const work = nodePathJoin(root, 'Project');
      make(work);
      make(nodePathJoin(work, 'node_modules', '.bin'));
      make(nodePathJoin(root, 'good'));
      const good = nodePathJoin(root, 'good', 'uvx');
      const find = (entry) => findExecutable('uvx', { env: { PATH: `${entry}:${nodePathJoin(root, 'good')}` }, cwd: work });
      assert.equal(find(nodePathJoin(root, 'PROJECT')), good);
      assert.equal(find(nodePathJoin(root, 'project')), good);
      assert.equal(find(nodePathJoin(root, 'Project', 'Node_Modules', '.BIN')), good);
      assert.equal(find(nodePathJoin(root, 'PROJECT', 'NODE_MODULES', '.bin')), good);
    } finally {
      fs.rmSync(root, { recursive: true, force: true });
    }
  },
);

test(
  'case-insensitive volume: a project npm bin stored on disk as Node_Modules/.BIN is still skipped',
  { skip: process.platform === 'win32' },
  (t) => {
    const root = fs.realpathSync.native(fs.mkdtempSync(nodePathJoin(os.tmpdir(), 'gb-npmcase-')));
    try {
      if (!caseInsensitive(root)) {
        t.skip('the temporary folder is on a case-sensitive volume');
        return;
      }
      const make = (dir) => {
        fs.mkdirSync(dir, { recursive: true });
        fs.writeFileSync(nodePathJoin(dir, 'uvx'), '#!/bin/sh\n');
        fs.chmodSync(nodePathJoin(dir, 'uvx'), 0o755);
      };
      const work = nodePathJoin(root, 'project');
      const stored = nodePathJoin(work, 'Node_Modules', '.BIN');
      make(stored);
      make(nodePathJoin(root, 'good'));
      assert.deepEqual(fs.readdirSync(work), ['Node_Modules']);
      assert.deepEqual(fs.readdirSync(nodePathJoin(work, 'Node_Modules')), ['.BIN']);
      fs.mkdirSync(nodePathJoin(root, 'link'));
      fs.symlinkSync(nodePathJoin(stored, 'uvx'), nodePathJoin(root, 'link', 'uvx'));
      const good = nodePathJoin(root, 'good', 'uvx');
      const find = (entry) => findExecutable('uvx', { env: { PATH: `${entry}:${nodePathJoin(root, 'good')}` }, cwd: work });
      assert.equal(find(stored), good);
      assert.equal(find(nodePathJoin(work, 'NODE_MODULES', '.bin')), good);
      assert.equal(find(nodePathJoin(work, 'node_modules', '.bin')), good);
      assert.equal(find(nodePathJoin(root, 'link')), good);
    } finally {
      fs.rmSync(root, { recursive: true, force: true });
    }
  },
);

/** Runs `body` with `fs.realpathSync.native` throwing EACCES for the paths `fails` accepts; the JS resolver is kept. */
function withNativeFault(fails, body) {
  const native = fs.realpathSync.native;
  fs.realpathSync.native = (value, ...rest) => {
    if (fails(String(value))) {
      throw Object.assign(new Error(`EACCES: ${value}`), { code: 'EACCES' });
    }
    return native(value, ...rest);
  };
  try {
    return body();
  } finally {
    fs.realpathSync.native = native;
  }
}

test(
  'a native resolver failure skips the entry and never falls back to the spelling of the path',
  { skip: process.platform === 'win32' },
  (t) => {
    const root = fs.realpathSync.native(fs.mkdtempSync(nodePathJoin(os.tmpdir(), 'gb-fault-')));
    try {
      if (!caseInsensitive(root)) {
        t.skip('the temporary folder is on a case-sensitive volume');
        return;
      }
      for (const dir of ['Project', 'good']) {
        fs.mkdirSync(nodePathJoin(root, dir));
        fs.writeFileSync(nodePathJoin(root, dir, 'uvx'), '#!/bin/sh\n');
        fs.chmodSync(nodePathJoin(root, dir, 'uvx'), 0o755);
      }
      const work = nodePathJoin(root, 'Project');
      const alias = nodePathJoin(root, 'PROJECT');
      const options = { env: { PATH: `${alias}:${nodePathJoin(root, 'good')}` }, cwd: work };
      const found = withNativeFault((value) => value.startsWith(alias), () => findExecutable('uvx', options));
      assert.equal(found, nodePathJoin(root, 'good', 'uvx'));
    } finally {
      fs.rmSync(root, { recursive: true, force: true });
    }
  },
);

test('a current directory the native resolver cannot resolve finds nothing', { skip: process.platform === 'win32' }, () => {
  const root = fs.realpathSync.native(fs.mkdtempSync(nodePathJoin(os.tmpdir(), 'gb-fault-cwd-')));
  try {
    fs.mkdirSync(nodePathJoin(root, 'good'));
    fs.writeFileSync(nodePathJoin(root, 'good', 'uvx'), '#!/bin/sh\n');
    fs.chmodSync(nodePathJoin(root, 'good', 'uvx'), 0o755);
    const work = fs.mkdtempSync(nodePathJoin(root, 'w-'));
    const options = { env: { PATH: nodePathJoin(root, 'good') }, cwd: work };
    assert.equal(findExecutable('uvx', options), nodePathJoin(root, 'good', 'uvx'));
    assert.equal(withNativeFault((value) => value === work, () => findExecutable('uvx', options)), null);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('Windows: a UNC host without a share and device namespace paths are skipped', () => {
  const seen = [];
  const found = findExecutable('uvx', {
    ...WINDOWS,
    env: { PATH: '\\\\server;\\\\.\\Tools;\\\\?\\C:\\Tools;//./Tools;\\\\server\\share\\bin' },
    isExecutable: (file) => {
      seen.push(file);
      return true;
    },
  });
  assert.equal(found, '\\\\server\\share\\bin\\uvx.exe');
  assert.deepEqual(seen, ['\\\\server\\share\\bin\\uvx.exe']);
});

test(
  'case-insensitive volume: a failed probe of node_modules/.bin skips the entry instead of reading it as another folder',
  { skip: process.platform === 'win32' },
  (t) => {
    const root = fs.realpathSync.native(fs.mkdtempSync(nodePathJoin(os.tmpdir(), 'gb-probe-')));
    try {
      if (!caseInsensitive(root)) {
        t.skip('the temporary folder is on a case-sensitive volume');
        return;
      }
      const make = (dir) => {
        fs.mkdirSync(dir, { recursive: true });
        fs.writeFileSync(nodePathJoin(dir, 'uvx'), '#!/bin/sh\n');
        fs.chmodSync(nodePathJoin(dir, 'uvx'), 0o755);
      };
      const work = nodePathJoin(root, 'project');
      const stored = nodePathJoin(work, 'Node_Modules', '.BIN');
      make(stored);
      make(nodePathJoin(root, 'good'));
      const probe = nodePathJoin(work, 'node_modules', '.bin');
      const options = { env: { PATH: `${stored}:${nodePathJoin(root, 'good')}` }, cwd: work };
      const found = withNativeFault((value) => value === probe, () => findExecutable('uvx', options));
      assert.equal(found, nodePathJoin(root, 'good', 'uvx'));
    } finally {
      fs.rmSync(root, { recursive: true, force: true });
    }
  },
);
