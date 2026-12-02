'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { test } = require('node:test');
const { buildRelease } = require('./build-release');
const { readPackageJson } = require('app-builder-lib/out/util/packageMetadata');
const { AppInfo } = require('app-builder-lib/out/appInfo');

for (const publicVersion of ['0.9.1.0', '0.9.1.1', '0.9.1.2', '0.9.1.3', '0.9.1.4', '0.9.1.5', '0.9.1.6', '0.9.1.7', '0.9.2.0', '0.9.2.1', '0.9.2.2', '0.9.2.3', '0.9.2.4', '0.9.2.5', '0.9.2.6', '0.9.2.7', '0.9.2.8', '0.9.2.9', '0.9.2.10', '0.9.2.11', '0.9.2.12']) test(`four-part release ${publicVersion} preserves public and Windows versions through the real builder metadata reader`, async () => {
  const [major, minor, patch, buildNumber] = publicVersion.split('.');
  const stagedVersion = [major, minor, patch].join('.');
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'cyrene-version-'));
  const manifestPath = path.join(dir, 'package.json');
  const original = JSON.stringify({ name: 'cyrene', version: publicVersion, description: 'Cyrene' });
  fs.writeFileSync(manifestPath, original);
  let metadata;
  try {
    assert.equal(buildRelease(['--win'], { directory: dir, run: (_command, args) => {
      const staged = JSON.parse(fs.readFileSync(manifestPath, 'utf8'));
      assert.equal(staged.version, stagedVersion);
      assert.ok(args.includes(`--config.extraMetadata.version=${publicVersion}`));
      assert.ok(args.includes(`--config.buildVersion=${publicVersion}`));
      assert.ok(args.includes(`--config.buildNumber=${buildNumber}`));
      // Copy the staged input so the asynchronous reader sees it after restoration.
      const stagedPath = path.join(dir, 'staged.json');
      fs.writeFileSync(stagedPath, JSON.stringify(staged));
      metadata = readPackageJson(stagedPath);
      return { status: 0 };
    } }), 0);
    const info = new AppInfo({ metadata: { ...await metadata, version: publicVersion }, config: { buildVersion: publicVersion, buildNumber } });
    assert.equal(info.version, publicVersion);
    assert.equal(info.buildVersion, publicVersion);
    assert.equal(info.getVersionInWeirdWindowsForm(), publicVersion);
    assert.equal(info.channel, null);
    assert.equal(fs.readFileSync(manifestPath, 'utf8'), original);
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});

for (const fails of [false, true]) test(`packaging restores the manifest after ${fails ? 'an exception' : 'a failed build'}`, () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'cyrene-version-'));
  const manifestPath = path.join(dir, 'package.json');
  const original = '{"name":"cyrene","version":"0.9.1.0"}\n';
  fs.writeFileSync(manifestPath, original);
  const run = () => { if (fails) throw new Error('build failed'); return { status: 7 }; };
  try {
    if (fails) assert.throws(() => buildRelease([], { directory: dir, run }), /build failed/);
    else assert.equal(buildRelease([], { directory: dir, run }), 7);
    assert.equal(fs.readFileSync(manifestPath, 'utf8'), original);
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});
