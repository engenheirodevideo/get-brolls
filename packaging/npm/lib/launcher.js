'use strict';

const { spawn } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const nodePath = require('node:path');

const PYTHON = '3.13';
const NOT_FOUND = 127;
const NOT_RUNNABLE = 126;
const FORWARD = 'forward';
const WAIT = 'wait';

const HINT = [
  'getbrolls runs the Python package of the same version and needs uv (uvx) on the PATH.',
  'Install uv, open a new terminal and run the command again:',
  '  macOS:   brew install uv',
  '  Windows: winget install --id=astral-sh.uv -e',
  '  Linux:   curl -LsSf https://astral.sh/uv/install.sh | sh',
  'More options: https://docs.astral.sh/uv/getting-started/installation/',
  'Without npx, install the command with pipx instead: pipx install getbrolls',
  '',
].join('\n');

/** The runners to try, in order (only uvx: pipx run can pick a local `__pypackages__` app), for exactly `version` of the PyPI package. */
function runners(version, args) {
  const requirement = `getbrolls==${version}`;
  return [{ command: 'uvx', args: ['--isolated', '--python', PYTHON, requirement, ...args] }];
}

/**
 * What to do with each signal the launcher listens for. `WAIT` keeps a listener (so the default action does not
 * end the launcher before its child) and does nothing else; `FORWARD` sends the signal to the child.
 *
 * With a terminal, Ctrl-C, Ctrl-backslash and the hangup reach the whole foreground group, the child included, so
 * forwarding them would deliver each one twice. Without a terminal nothing but the launcher gets them, so they
 * are forwarded. SIGTERM is always aimed at one process and is forwarded on POSIX. On Windows `child.kill` ends
 * the child abruptly instead of signalling it, so nothing is forwarded: the console delivers Ctrl-C and
 * Ctrl-Break to every process attached to it.
 */
function signalPlan({ platform, terminal }) {
  if (platform === 'win32') {
    return { SIGINT: WAIT, SIGBREAK: WAIT, SIGHUP: WAIT };
  }
  const group = terminal ? WAIT : FORWARD;
  return { SIGINT: group, SIGQUIT: group, SIGHUP: group, SIGTERM: FORWARD };
}

function hasTerminal(proc) {
  return [proc.stdin, proc.stdout, proc.stderr].some((stream) => Boolean(stream && stream.isTTY));
}

/** The name of the `PATH` variable: Windows keeps the letter case that it was set with, usually `Path`. */
function pathName(env, platform) {
  return (platform === 'win32' && Object.keys(env).find((name) => name.toUpperCase() === 'PATH')) || 'PATH';
}

function isExecutableFile(file, platform) {
  try {
    if (!fs.statSync(file).isFile()) {
      return false;
    }
    if (platform !== 'win32') {
      fs.accessSync(file, fs.constants.X_OK);
    }
    return true;
  } catch {
    return false;
  }
}

/** Splits a Windows PATH on `;` outside double quotes and drops the quotes. */
function splitWindowsPath(value) {
  const entries = [];
  let current = '';
  let quoted = false;
  for (const char of value) {
    if (char === '"') {
      quoted = !quoted;
    } else if (char === ';' && !quoted) {
      entries.push(current);
      current = '';
    } else {
      current += char;
    }
  }
  entries.push(current);
  return entries;
}

/** Whether the path has a `node_modules/.bin`, in any letter case: a volume that ignores it can hold either. */
function inNodeModulesBin(value) {
  const parts = value.toLowerCase().split(/[\\/]+/);
  return parts.some((part, index) => part === 'node_modules' && parts[index + 1] === '.bin');
}

/**
 * The real path of `value` with the names as the disk spells them, so a folder is the same in any letter case on a
 * volume that ignores it. Some Windows volumes do not answer the native call; the other one keeps the case given.
 */
function realpathOnDisk(value) {
  try {
    return fs.realpathSync.native(value);
  } catch {
    return fs.realpathSync(value);
  }
}

/** The `node_modules/.bin` of `folder` and of every folder above it, which npm puts on the `PATH`. */
function npmBinsUpward(folder, pathModule) {
  const bin = pathModule.join(folder, 'node_modules', '.bin');
  const parent = pathModule.dirname(folder);
  return parent === folder ? [bin] : [bin, ...npmBinsUpward(parent, pathModule)];
}

/**
 * Walks `PATH` and returns `{ file, childEnv }`: the absolute path of the first `name` that is an executable file (or
 * `null`), and the environment for it, with a `PATH` without the skipped entries, so that it does not find there the
 * programs that it needs either (`uvx` looks for a Python on the `PATH`).
 *
 * Skipped: empty, relative and current-directory entries (a file planted in the working directory is never
 * picked; Windows looks there first for a bare name), every npm folder (npm puts the project's own ones first) and
 * every entry whose real path cannot be read, a missing one included. An npm folder is a `node_modules/.bin`, any
 * folder below it, and the folder that it leads to when it is a link: of the current directory, of the ones above it
 * and of the `PATH`. An executable is skipped too when its real path cannot be read, is in an npm folder, or is in the
 * current directory tree while its PATH entry is not. On Windows only `<name>.exe` counts.
 */
function locate(name, options = {}) {
  const platform = options.platform || process.platform;
  const pathModule = options.pathModule || nodePath;
  const env = options.env || process.env;
  const isExecutable = options.isExecutable || ((file) => isExecutableFile(file, platform));
  const windows = platform === 'win32';
  const realpath = options.realpath || realpathOnDisk;
  const compared = (value) => (windows ? value.toLowerCase() : value);
  const canonical = (value) => {
    try {
      return compared(realpath(pathModule.resolve(value)));
    } catch {
      return null;
    }
  };
  const inside = (child, parent) => {
    const relative = pathModule.relative(parent, child);
    // `..` is the way out only as a whole component: `..tools` is a folder of the parent.
    return relative.split(pathModule.sep, 1)[0] !== '..' && !pathModule.isAbsolute(relative);
  };
  const cwd = pathModule.resolve(options.cwd || process.cwd());
  const here = canonical(cwd) || compared(cwd);
  const file = windows ? `${name}.exe` : name;
  const variable = pathName(env, platform);
  const value = env[variable] || '';
  const entries = (windows ? splitWindowsPath(value) : value.split(pathModule.delimiter)).filter(
    (entry) => entry !== '' && pathModule.isAbsolute(entry),
  );
  const npmBins = new Set([...npmBinsUpward(cwd, pathModule), ...entries.filter(inNodeModulesBin)].map(canonical));
  const isNpmFolder = (folder) => inNodeModulesBin(folder) || npmBins.has(folder);
  const isUsable = (candidate, directory) => {
    const target = isExecutable(candidate) ? canonical(candidate) : null;
    return (
      target !== null &&
      !isNpmFolder(pathModule.dirname(target)) &&
      (inside(directory, here) || !inside(target, here))
    );
  };
  const kept = entries
    .map((entry) => ({ entry, directory: canonical(entry) }))
    .filter(
      ({ entry, directory }) =>
        directory !== null && directory !== here && !inNodeModulesBin(entry) && !isNpmFolder(directory),
    );
  const found = kept.find(({ entry, directory }) => isUsable(pathModule.join(entry, file), directory));
  const childPath = kept.map(({ entry }) => (windows && entry.includes(';') ? `"${entry}"` : entry));
  return {
    file: found ? pathModule.join(found.entry, file) : null,
    childEnv: { ...env, [variable]: childPath.join(pathModule.delimiter) },
  };
}

/** The absolute path of the first usable `name` of the `PATH`, or `null`: see `locate`. */
function findExecutable(name, options) {
  return locate(name, options).file;
}

function exitCodeFor(signal) {
  return 128 + (os.constants.signals[signal] || 0);
}

/**
 * Starts `runner` with the terminal inherited and resolves with how it ended:
 * `{ missing: true }` when the executable does not exist, `{ error }` for any other failure to start,
 * `{ code, signal }` once it exits. The command is never run through a shell and the arguments are untouched.
 */
function attempt(runner, { spawnFn, proc, plan, env }) {
  return new Promise((resolve) => {
    let child;
    try {
      child = spawnFn(runner.command, runner.args, { stdio: 'inherit', shell: false, env });
    } catch (error) {
      resolve(error.code === 'ENOENT' ? { missing: true } : { error });
      return;
    }
    const listeners = Object.entries(plan).map(([signal, action]) => {
      const listener = () => {
        if (action !== FORWARD) {
          return;
        }
        try {
          child.kill(signal);
        } catch {
          // The child already ended; its exit event settles the result.
        }
      };
      try {
        proc.on(signal, listener);
      } catch {
        return null;
      }
      return [signal, listener];
    }).filter(Boolean);
    const detach = () => {
      for (const [signal, listener] of listeners) {
        proc.removeListener(signal, listener);
      }
    };
    child.once('error', (error) => {
      detach();
      resolve(error.code === 'ENOENT' ? { missing: true } : { error });
    });
    child.once('exit', (code, signal) => {
      detach();
      resolve({ code, signal });
    });
  });
}

/** Runs the Python package and ends the process with the child's outcome. */
async function main({ version, args, spawnFn = spawn, proc = process, stderr = process.stderr, ...host }) {
  const platform = host.platform || process.platform;
  const terminal = host.terminal === undefined ? hasTerminal(proc) : host.terminal;
  const plan = signalPlan({ platform, terminal });
  for (const runner of runners(version, args)) {
    const { file, childEnv } = locate(runner.command, host);
    if (file === null) {
      continue;
    }
    const result = await attempt({ ...runner, command: file }, { spawnFn, proc, plan, env: childEnv });
    if (result.missing) {
      continue;
    }
    if (result.error) {
      stderr.write(`getbrolls: could not start ${file}: ${result.error.message}\n`);
      return proc.exit(NOT_RUNNABLE);
    }
    if (result.signal) {
      // Die from the same signal so the parent shell sees what happened; fall back to the usual 128+n.
      proc.kill(proc.pid, result.signal);
      return proc.exit(exitCodeFor(result.signal));
    }
    return proc.exit(result.code);
  }
  stderr.write(HINT);
  return proc.exit(NOT_FOUND);
}

module.exports = { main, runners, attempt, findExecutable, locate, exitCodeFor, HINT, NOT_FOUND, NOT_RUNNABLE, FORWARD, WAIT, signalPlan, PYTHON };
