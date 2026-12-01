'use strict';

const crypto = require('crypto');

function versionParts(value) {
  const match = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$/.exec(value || '');
  return match ? match.slice(1).map(Number) : null;
}

function compareVersions(a, b) {
  const left = versionParts(a);
  const right = versionParts(b);
  if (!left || !right) throw new Error('Versão da extensão inválida');
  for (let i = 0; i < 3; i += 1) if (left[i] !== right[i]) return left[i] < right[i] ? -1 : 1;
  return 0;
}

function releaseAsset(release) {
  if (!release || release.draft || release.prerelease) return null;
  const match = /^vscode-v(\d+\.\d+\.\d+)$/.exec(release.tag_name || '');
  if (!match || !versionParts(match[1])) return null;
  const assets = (release.assets || []).filter((asset) => asset.name === `yabook-${match[1]}.vsix` && asset.state === 'uploaded');
  if (assets.length !== 1 || !/^sha256:[a-f0-9]{64}$/i.test(assets[0].digest || '') ||
      !Number.isSafeInteger(assets[0].size) || assets[0].size < 1 || assets[0].size > 50 * 1024 * 1024) return null;
  return { version: match[1], tag: release.tag_name, name: assets[0].name, digest: assets[0].digest.toLowerCase(), size: assets[0].size };
}

function plan(installedVersion, releases) {
  if (!versionParts(installedVersion)) throw new Error('Versão instalada não identificada');
  const available = releases.map(releaseAsset).filter(Boolean).sort((a, b) => compareVersions(b.version, a.version));
  const latest = available[0];
  if (!latest) throw new Error('Nenhuma release verificável da extensão disponível');
  const comparison = compareVersions(latest.version, installedVersion);
  if (comparison <= 0) return { status: comparison === 0 ? 'atualizada' : 'versao_local_mais_recente', installedVersion };
  const previous = available.find((release) => release.version === installedVersion);
  if (!previous) return { status: 'revisao', reason: 'Versão instalada sem release verificável para recuperação', latest };
  return { status: 'disponivel', latest, previous };
}

function verify(data, asset) {
  return data.length === asset.size && crypto.createHash('sha256').update(data).digest('hex') === asset.digest.slice(7);
}

function validateManifest(manifest, asset, editorVersion) {
  if (!manifest || manifest.publisher !== 'yalabs' || manifest.name !== 'yabook' || manifest.version !== asset.version) {
    throw new Error('Identidade ou versão do VSIX não corresponde à release');
  }
  const engine = /^\^(\d+\.\d+\.\d+)$/.exec(manifest.engines?.vscode || '');
  const minimum = engine && versionParts(engine[1]);
  const current = versionParts(editorVersion);
  if (!minimum || !current || minimum[0] === 0 || current[0] !== minimum[0] || compareVersions(editorVersion, engine[1]) < 0) {
    throw new Error('Compatibilidade do VS Code não confirmada');
  }
}

module.exports = { versionParts, compareVersions, releaseAsset, plan, verify, validateManifest };
