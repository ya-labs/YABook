'use strict';
const releases = require('./releases');

// Entrada e instalação são injetadas para testar falha e recuperação sem tocar no host.
async function update({ installedVersion, editorVersion, available, download, inspect, verifyInstalled, saveBackup, install, installed }) {
  const plan = releases.plan(installedVersion, available);
  if (plan.status !== 'disponivel') return plan;
  async function validated(asset) {
    const bytes = await download(asset);
    if (!Buffer.isBuffer(bytes) || bytes.length > 50 * 1024 * 1024 || !releases.verify(bytes, asset)) {
      throw new Error(`VSIX inválido ou hash divergente: ${asset.version}`);
    }
    releases.validateManifest(await inspect(bytes), asset, editorVersion);
    return bytes;
  }
  const previous = await validated(plan.previous);
  const next = await validated(plan.latest);
  if (!await verifyInstalled(plan.previous, previous) || await installed() !== installedVersion) {
    return { status: 'revisao', reason: 'Instalação atual não corresponde à release anterior; atualização preservada' };
  }
  const backup = await saveBackup(plan.previous, previous);
  if (!backup) throw new Error('Backup da extensão não foi confirmado');
  try {
    await install(plan.latest, next);
    if (await installed() !== plan.latest.version) throw new Error('Versão instalada não corresponde à release');
  } catch (error) {
    try {
      await install(plan.previous, previous);
      if (await installed() !== plan.previous.version) throw new Error('Versão anterior não confirmada');
    } catch (recovery) {
      throw new Error(`Atualização falhou e recuperação não foi confirmada: ${recovery.message}`, { cause: error });
    }
    throw new Error('Atualização falhou; versão anterior recuperada', { cause: error });
  }
  return { status: 'atualizada', version: plan.latest.version, backup, reloadRequired: true };
}

module.exports = { update };
