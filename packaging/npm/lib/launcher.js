'use strict';

const { spawn } = require('node:child_process');
const os = require('node:os');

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
async function main({ version, args, spawnFn = spawn, proc = process, stderr = process.stderr }) {
  for (const runner of runners(version, args)) {
    const result = await attempt(runner, { spawnFn, proc });
    if (result.missing) {
      continue;
    }
    if (result.error) {
      stderr.write(`getbrolls: could not start ${runner.command}: ${result.error.message}\n`);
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

module.exports = { main, runners, attempt, exitCodeFor, HINT, NOT_FOUND, NOT_RUNNABLE, FORWARDED, PYTHON };
