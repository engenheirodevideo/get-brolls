'use strict';

const { spawn } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const nodePath = require('node:path');

const PYTHON = '3.13';
const NOT_FOUND = 127;
const NOT_RUNNABLE = 126;
// The signals the launcher passes on to the child. Windows only raises SIGINT, SIGTERM, SIGHUP (console
// closed) and SIGBREAK; listening for the others there is a no-op.
const FORWARDED = ['SIGINT', 'SIGTERM', 'SIGHUP', 'SIGQUIT', 'SIGBREAK'];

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
  return [{ command: 'uvx', args: ['--python', PYTHON, requirement, ...args] }];
}

function pathVariable(env, platform) {
  if (platform !== 'win32') {
    return env.PATH;
  }
  const key = Object.keys(env).find((name) => name.toUpperCase() === 'PATH');
  return key === undefined ? undefined : env[key];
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

/**
 * Walks `PATH` and returns the absolute path of the first `name` that is an executable file, or `null`.
 * Empty, relative and current-directory entries are skipped, so a file planted in the working directory is
 * never picked (Windows looks there first for a bare name). On Windows only `<name>.exe` counts.
 */
function findExecutable(name, options = {}) {
  const platform = options.platform || process.platform;
  const pathModule = options.pathModule || nodePath;
  const env = options.env || process.env;
  const isExecutable = options.isExecutable || ((file) => isExecutableFile(file, platform));
  const windows = platform === 'win32';
  const realpath = options.realpath || ((value) => fs.realpathSync(value));
  const canonical = (value) => {
    let resolved = pathModule.resolve(value);
    try {
      resolved = realpath(resolved);
    } catch {
      // A directory that does not exist keeps its lexical form.
    }
    return windows ? resolved.toLowerCase() : resolved;
  };
  const here = canonical(options.cwd || process.cwd());
  const file = windows ? `${name}.exe` : name;
  const entries = (pathVariable(env, platform) || '').split(pathModule.delimiter);
  for (const raw of entries) {
    const entry = windows ? raw.replace(/^"(.*)"$/, '$1') : raw;
    if (entry === '' || !pathModule.isAbsolute(entry) || canonical(entry) === here) {
      continue;
    }
    const candidate = pathModule.join(entry, file);
    if (isExecutable(candidate)) {
      return candidate;
    }
  }
  return null;
}

function exitCodeFor(signal) {
  return 128 + (os.constants.signals[signal] || 0);
}

/**
 * Starts `runner` with the terminal inherited and resolves with how it ended:
 * `{ missing: true }` when the executable does not exist, `{ error }` for any other failure to start,
 * `{ code, signal }` once it exits. The command is never run through a shell and the arguments are untouched.
 */
function attempt(runner, { spawnFn, proc }) {
  return new Promise((resolve) => {
    let child;
    try {
      child = spawnFn(runner.command, runner.args, { stdio: 'inherit', shell: false });
    } catch (error) {
      resolve(error.code === 'ENOENT' ? { missing: true } : { error });
      return;
    }
    const listeners = FORWARDED.map((signal) => {
      const listener = () => {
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
  for (const runner of runners(version, args)) {
    const file = findExecutable(runner.command, host);
    if (file === null) {
      continue;
    }
    const result = await attempt({ ...runner, command: file }, { spawnFn, proc });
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

module.exports = { main, runners, attempt, findExecutable, exitCodeFor, HINT, NOT_FOUND, NOT_RUNNABLE, FORWARDED, PYTHON };
