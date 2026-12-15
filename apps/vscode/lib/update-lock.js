'use strict';

const { spawn } = require('child_process');
const { once } = require('events');

// A trava pertence ao processo auxiliar. Se o host ou o auxiliar cair,
// o pipe fecha ou o sistema libera a trava, mesmo que o arquivo fique.
const LOCK = `
import os
import sys

with open(sys.argv[1], 'a+b') as lock:
    try:
        if os.name == 'nt':
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        if error.errno not in (11, 13, 35, 36):
            raise
        print('busy', flush=True)
    else:
        print('locked', flush=True)
        sys.stdin.buffer.read()
`;

async function acquire(python, path) {
  const child = spawn(python, ['-c', LOCK, path], { windowsHide: true, stdio: ['pipe', 'pipe', 'ignore'] });
  child.stdin.on('error', () => {});
  const done = once(child, 'close');
  let result = '';
  await new Promise((resolve, reject) => {
    child.once('error', reject);
    child.stdout.on('data', (chunk) => {
      result += chunk;
      if (result.includes('\n')) resolve();
    });
    child.once('close', resolve);
  }).catch(async (error) => { await done.catch(() => {}); throw error; });
  if (result.trim() !== 'locked') {
    await done;
    if (result.trim() === 'busy') return null;
    throw new Error('Não foi possível obter a trava de atualização');
  }
  return async () => {
    child.stdin.end();
    await done;
  };
}

module.exports = { acquire };
