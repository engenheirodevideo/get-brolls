'use strict';

const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const test = require('node:test');

const { main, runners, FORWARDED, HINT, NOT_FOUND, NOT_RUNNABLE } = require('../lib/launcher.js');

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

function setup(behaviour) {
  const calls = [];
  const proc = new FakeProcess();
  const lines = [];
  const spawnFn = (command, args, options) => {
    calls.push({ command, args, options });
    return behaviour(command, calls.length);
  };
  const stderr = { write: (text) => lines.push(text) };
  return { calls, proc, lines, spawnFn, stderr };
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
  assert.equal(env.calls[0].command, 'uvx');
  assert.deepEqual(env.calls[0].args, ['--python', '3.13', 'getbrolls==9.8.7', ...args]);
  assert.equal(env.calls[0].options.shell, false);
  assert.equal(env.calls[0].options.stdio, 'inherit');
  assert.deepEqual(env.proc.exits, [0]);
});

test('never starts pipx, even when uvx is missing', async () => {
  const env = setup(() => {
    throw enoent();
  });
  await main({ version: '1.2.3', args: ['doctor'], ...env });
  assert.deepEqual(
    env.calls.map((call) => call.command),
    ['uvx'],
  );
  assert.deepEqual(env.proc.exits, [NOT_FOUND]);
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

test('prints how to install uv and exits non-zero when neither exists', async () => {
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
  assert.match(env.lines.join(''), /could not start uvx: spawn EACCES/);
});

test('forwards signals to the child and removes its listeners afterwards', async () => {
  const child = new FakeChild();
  const env = setup(() => child);
  const done = main({ version: '1.2.3', args: [], ...env });
  for (const signal of FORWARDED) {
    assert.equal(env.proc.listenerCount(signal), 1, signal);
  }
  env.proc.emit('SIGTERM');
  env.proc.emit('SIGINT');
  assert.deepEqual(child.killed, ['SIGTERM', 'SIGINT']);
  child.emit('exit', 0, null);
  await done;
  for (const signal of FORWARDED) {
    assert.equal(env.proc.listenerCount(signal), 0, signal);
  }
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
  assert.deepEqual(list[0].args, ['--python', '3.13', 'getbrolls==2.6.4', 'x']);
});
