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

function pathVariable(env, platform) {
  if (platform !== 'win32') {
    return env.PATH;
  }
  const key = Object.keys(env).find((name) => name.toUpperCase() === 'PATH');
  return key === undefined ? undefined : env[key];
}

function isRegularFile(file) {
  try {
    return fs.statSync(file).isFile();
  } catch {
    return false;
  }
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

/**
 * Whether a PATH entry names one fixed folder. On Windows a rooted entry without a drive (`\Tools`) is relative to
 * the current drive, so only drive-qualified (`C:\`) and UNC share (`\\server\share`) paths count; a host without a
 * share and the device namespaces (`\\.\`, `\\?\`) do not.
 */
function isFixedDirectory(entry, windows, pathModule) {
  if (windows) {
    return /^[A-Za-z]:[\\/]/.test(entry) || /^[\\/]{2}(?![.?][\\/])[^\\/]+[\\/][^\\/]+/.test(entry);
  }
  return pathModule.isAbsolute(entry);
}

/**
 * Whether a PATH entry has a `..` component. Joining or resolving it would collapse `..` before the file system is
 * asked, so `missing/..` or `link/..` could name a folder other than the one the shell would use: such an entry is
 * skipped.
 */
function hasParentSegment(entry) {
  return entry.split(/[\\/]/).includes('..');
}

/**
 * The real path of `value` with the spelling stored on disk (`realpath(3)` on POSIX, the final path on Windows), so
 * another capitalisation or a Windows short name cannot pass as a different folder. Throws when the native call
 * cannot resolve it: there is no fallback to a resolution that keeps the spelling given.
 */
function realpathOnDisk(value) {
  return fs.realpathSync.native(value);
}

function inNodeModulesBin(resolved) {
  const parts = resolved.split(/[\\/]+/);
  return parts.some((part, index) => part === 'node_modules' && parts[index + 1] === '.bin');
}

/**
 * Walks `PATH` like `locateExecutable` and returns the absolute path of the first executable `name`, or `null`.
 */
function findExecutable(name, options = {}) {
  return locateExecutable(name, options).file;
}

/**
 * Walks `PATH` and returns `{ file, unusable }`: `file` is the absolute path of the first `name` that is an
 * executable file (or `null`); `unusable` is the first one that is a regular file without execute permission (or
 * `null`), reported when no executable is found, as a shell does.
 * Skipped: empty, relative, drive-less rooted (Windows), `..`-bearing and current-directory entries (a file planted
 * in the working directory is never picked; Windows looks there first for a bare name), every `node_modules/.bin`
 * entry (npm puts the project's own ones first), any file whose real path is inside a `node_modules/.bin` or in the
 * current directory tree while its PATH entry is not, and any entry or file whose real path cannot be resolved.
 * Folders are compared by their real path as stored on disk, so a different capitalisation on a case-insensitive
 * volume names the same folder. On Windows only `<name>.exe` counts.
 */
function locateExecutable(name, options = {}) {
  const platform = options.platform || process.platform;
  const pathModule = options.pathModule || nodePath;
  const env = options.env || process.env;
  const isExecutable = options.isExecutable || ((file) => isExecutableFile(file, platform));
  // An injected `isExecutable` without `isFile` describes the whole file system: nothing else exists.
  const isFile = options.isFile || (options.isExecutable ? () => false : isRegularFile);
  const windows = platform === 'win32';
  const realpath = options.realpath || realpathOnDisk;
  // The real path as the file system spells it, or `null` when it cannot be resolved: a path that cannot be
  // canonicalised is never compared by its spelling.
  const canonical = (value) => {
    try {
      const resolved = realpath(pathModule.resolve(value));
      return windows ? resolved.toLowerCase() : resolved;
    } catch {
      return null;
    }
  };
  // Outside means `..` itself or a path that starts with `..` and a separator: `..tools` is a folder inside.
  const inside = (child, parent) => {
    const relative = pathModule.relative(parent, child);
    const up = relative === '..' || relative.startsWith(`..${pathModule.sep}`);
    return !up && !pathModule.isAbsolute(relative);
  };
  const here = canonical(options.cwd || process.cwd());
  if (here === null) {
    // Without the real current directory nothing can be compared with it: no candidate is safe to pick.
    return { file: null, unusable: null };
  }
  // Whether `value` resolves to `folder`: `true`, `false`, or `null` when the file system cannot tell (an error other
  // than the path not existing), which the caller treats as a match.
  const resolvesTo = (value, folder) => {
    try {
      const resolved = realpath(pathModule.resolve(value));
      return (windows ? resolved.toLowerCase() : resolved) === folder;
    } catch (error) {
      return error && (error.code === 'ENOENT' || error.code === 'ENOTDIR') ? false : null;
    }
  };
  // A folder is an npm bin folder when it is one by name, or when `<grandparent>/node_modules/.bin` resolves to it:
  // on a case-insensitive volume `Node_Modules/.BIN` is stored with another spelling but is the same folder. A probe
  // that cannot be answered counts as an npm bin folder, so the entry is skipped.
  const npmBin = (folder) => {
    if (inNodeModulesBin(folder)) {
      return true;
    }
    for (let current = folder; pathModule.dirname(current) !== current; current = pathModule.dirname(current)) {
      const grandparent = pathModule.dirname(pathModule.dirname(current));
      if (resolvesTo(pathModule.join(grandparent, 'node_modules', '.bin'), current) !== false) {
        return true;
      }
    }
    return false;
  };
  const file = windows ? `${name}.exe` : name;
  const value = pathVariable(env, platform) || '';
  const entries = windows ? splitWindowsPath(value) : value.split(pathModule.delimiter);
  let unusable = null;
  for (const entry of entries) {
    if (entry === '' || !isFixedDirectory(entry, windows, pathModule) || hasParentSegment(entry)) {
      continue;
    }
    const directory = canonical(entry);
    if (directory === null || directory === here || inNodeModulesBin(windows ? entry.toLowerCase() : entry) || npmBin(directory)) {
      continue;
    }
    const candidate = pathModule.join(entry, file);
    const executable = isExecutable(candidate);
    if (!executable && !isFile(candidate)) {
      continue;
    }
    const target = canonical(candidate);
    if (target === null) {
      continue;
    }
    // A file sitting directly in the current directory is never picked, whatever PATH entry leads to it.
    const atRoot = pathModule.dirname(target) === here;
    if (npmBin(pathModule.dirname(target)) || atRoot || (inside(target, here) && !inside(directory, here))) {
      continue;
    }
    if (executable) {
      return { file: candidate, unusable };
    }
    unusable = unusable || candidate;
  }
  return { file: null, unusable };
}

function exitCodeFor(signal) {
  return 128 + (os.constants.signals[signal] || 0);
}

/**
 * Starts `runner` with the terminal inherited and resolves with how it ended:
 * `{ missing: true }` when the executable does not exist, `{ error }` for any other failure to start,
 * `{ code, signal }` once it exits. The command is never run through a shell and the arguments are untouched.
 */
function attempt(runner, { spawnFn, proc, plan }) {
  return new Promise((resolve) => {
    let child;
    try {
      child = spawnFn(runner.command, runner.args, { stdio: 'inherit', shell: false });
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
    const { file, unusable } = locateExecutable(runner.command, host);
    if (file === null && unusable !== null) {
      stderr.write(`getbrolls: ${unusable} is not executable; give it execute permission or reinstall uv.\n`);
      return proc.exit(NOT_RUNNABLE);
    }
    if (file === null) {
      continue;
    }
    const result = await attempt({ ...runner, command: file }, { spawnFn, proc, plan });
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

module.exports = { main, runners, attempt, findExecutable, locateExecutable, exitCodeFor, HINT, NOT_FOUND, NOT_RUNNABLE, FORWARD, WAIT, signalPlan, PYTHON };
