'use strict';
const { readdirSync } = require('fs');
const path = require('path');
const { spawnSync } = require('child_process');

const directory = path.join(__dirname, '..', 'test');
const files = readdirSync(directory).filter((name) => name.endsWith('.test.js'))
  .sort().map((name) => path.join(directory, name));
if (!files.length) throw new Error('Nenhum teste da extensão encontrado');
const result = spawnSync(process.execPath, ['--test', ...files], { stdio: 'inherit' });
if (result.error) throw result.error;
process.exitCode = result.status === null ? 1 : result.status;
