'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('crypto');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawnSync } = require('child_process');

const ROOT = path.resolve(__dirname, '../..');
const VERIFIER = path.join(ROOT, 'scripts/provenance/verify-manifest.cjs');
const WRAPPER = path.join(ROOT, 'scripts/provenance/verify-manifest');
const FIXTURE_DEV = path.join(__dirname, 'fixtures/valid.develop.json');
const FIXTURE_PROD = path.join(__dirname, 'fixtures/valid.production.json');

function loadFixture(name) {
  return JSON.parse(fs.readFileSync(name === 'prod' ? FIXTURE_PROD : FIXTURE_DEV, 'utf8'));
}

function fixtureHash(file) {
  return crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
}

function runWithManifest(obj, name = 'manifest.json', verifier = VERIFIER) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'rpr-'));
  const file = path.join(dir, name);
  const raw = typeof obj === 'string' ? obj : JSON.stringify(obj, null, 2);
  fs.writeFileSync(file, raw, 'utf8');
  const before = fs.readFileSync(file, 'utf8');
  const res = spawnSync(process.execPath, [verifier, file], { cwd: ROOT, encoding: 'utf8' });
  const after = fs.readFileSync(file, 'utf8');
  fs.rmSync(dir, { recursive: true, force: true });
  return { ...res, before, after };
}

function outputOf(res) {
  return (res.stderr || '') + (res.stdout || '');
}

function assertInvalid(res, pattern) {
  assert.notEqual(res.status, 0);
  assert.match(outputOf(res), pattern);
  assert.equal(res.before, res.after);
  assert.doesNotMatch(outputOf(res), /SUPER_SECRET|sk-live-secret|service_role_secret/i);
}

function assertValid(res) {
  assert.equal(res.status, 0, res.stderr);
  assert.match(res.stdout, /VALID:/);
  assert.match(res.stdout, /not cryptographically verified/);
  assert.match(res.stdout, /does NOT independently prove hosted deployment provenance/);
  assert.equal(res.before, res.after);
}

function assertNoOutputContains(res, tokens) {
  const output = outputOf(res);
  for (const token of tokens) {
    assert.ok(!output.includes(token), `diagnostic exposed ${token}`);
  }
}

function bindIdentity(manifest) {
  for (const artifact of [manifest.artifacts.worker, manifest.artifacts.container]) {
    artifact.release_id = manifest.release_id;
    artifact.source_commit_sha = manifest.source.commit_sha;
    artifact.environment = manifest.target.environment;
  }
  return manifest;
}

function runIdentityCase(label, mutate, markers) {
  const beforeHash = fixtureHash(FIXTURE_DEV);
  const m = loadFixture('dev');
  mutate(m);
  const res = runWithManifest(m, 'identity.json');
  assert.notEqual(res.status, 0, res.stderr);
  assert.match(outputOf(res), /schema validation failed at \/artifacts\//);
  assertNoOutputContains(res, markers);
  assert.equal(res.before, res.after);
  assert.equal(fixtureHash(FIXTURE_DEV), beforeHash);
  return res;
}

function setField(manifest, dotted, value) {
  const parts = dotted.split('.');
  let node = manifest;
  for (const part of parts.slice(0, -1)) node = node[part];
  node[parts[parts.length - 1]] = value;
}

/* ------------------------------------------------------------------ *
 * Existing regression coverage
 * ------------------------------------------------------------------ */

test('valid develop manifest passes', () => {
  const m = loadFixture('dev');
  const snapshot = structuredClone(m);
  const res = runWithManifest(m);
  assertValid(res);
  assert.deepEqual(m, snapshot);
});

test('valid production manifest passes', () => {
  const m = loadFixture('prod');
  const res = runWithManifest(m);
  assertValid(res);
});

test('valid full git sha accepted', () => {
  const m = loadFixture('dev');
  m.source.commit_sha = '0123456789abcdef0123456789abcdef01234567';
  // OCI revision must match the new source commit SHA
  m.artifacts.worker.oci_revision = '0123456789abcdef0123456789abcdef01234567';
  m.artifacts.container.oci_revision = '0123456789abcdef0123456789abcdef01234567';
  bindIdentity(m);
  const res = runWithManifest(m);
  assertValid(res);
});

test('valid sha256 container digest accepted', () => {
  const m = loadFixture('dev');
  m.artifacts.container.image_digest_sha256 = 'sha256:' + 'a'.repeat(64);
  const res = runWithManifest(m);
  assertValid(res);
});

test('valid worker and container artifact relationship passes', () => {
  const m = loadFixture('dev');
  assert.equal(m.build.build_id, m.artifacts.container.build_id);
  const res = runWithManifest(m);
  assertValid(res);
});

test('missing source commit sha fails', () => {
  const m = loadFixture('dev'); delete m.source.commit_sha;
  assertInvalid(runWithManifest(m), /commit_sha/);
});

test('abbreviated git sha fails', () => {
  const m = loadFixture('dev'); m.source.commit_sha = 'f6a7c32';
  assertInvalid(runWithManifest(m), /commit_sha/);
});

test('invalid sha characters fail', () => {
  const m = loadFixture('dev'); m.source.commit_sha = 'g'.repeat(40);
  assertInvalid(runWithManifest(m), /commit_sha/);
});

test('dirty worktree declaration fails', () => {
  const m = loadFixture('dev'); m.source.dirty_worktree = true;
  assertInvalid(runWithManifest(m), /dirty_worktree/);
});

test('missing worker version id fails', () => {
  const m = loadFixture('dev'); delete m.artifacts.worker.version_id;
  assertInvalid(runWithManifest(m), /version_id/);
});

test('missing container digest fails', () => {
  const m = loadFixture('dev'); delete m.artifacts.container.image_digest_sha256;
  assertInvalid(runWithManifest(m), /image_digest_sha256/);
});

test('malformed container digest fails', () => {
  const m = loadFixture('dev'); m.artifacts.container.image_digest_sha256 = 'sha256:short';
  assertInvalid(runWithManifest(m), /image_digest_sha256/);
});

test('unsupported environment fails', () => {
  const m = loadFixture('dev'); m.target.environment = 'staging';
  assertInvalid(runWithManifest(m), /environment/);
});

test('container build_id mismatch fails', () => {
  const m = loadFixture('dev'); m.artifacts.container.build_id = 'build-other';
  assertInvalid(runWithManifest(m), /build\.build_id|release binding/);
});

test('mismatched build identity where required fails', () => {
  const m = loadFixture('dev'); m.build.build_id = 'build-001'; m.artifacts.container.build_id = 'build-002';
  assertInvalid(runWithManifest(m), /build\.build_id/);
});

test('forbidden key at top level fails', () => {
  const m = loadFixture('dev'); m.api_key = 'sk-live-secret';
  assertInvalid(runWithManifest(m), /INVALID: forbidden credential-like field detected/);
});

test('forbidden key nested in object fails', () => {
  const m = loadFixture('dev'); m.build.service_role_key = 'service_role_secret';
  assertInvalid(runWithManifest(m), /INVALID: forbidden credential-like field detected/);
});

test('forbidden key nested inside array fails', () => {
  const m = loadFixture('dev'); m.artifacts.worker.events = [{ token: 'SUPER_SECRET' }];
  assertInvalid(runWithManifest(m), /INVALID: forbidden credential-like field detected/);
});

test('malformed json fails', () => {
  const res = runWithManifest('{not json', 'bad.json');
  assertInvalid(res, /malformed JSON/);
  assert.doesNotMatch(res.stderr, /not json/);
});

test('missing required schema section fails', () => {
  const m = loadFixture('dev'); delete m.integrity;
  assertInvalid(runWithManifest(m), /integrity/);
});

test('unexpected properties fail where schema forbids them', () => {
  const m = loadFixture('dev'); m.source.extra = 'nope';
  assertInvalid(runWithManifest(m), /unexpected property/);
});

/* ------------------------------------------------------------------ *
 * A. Schema-authoritative validation
 * ------------------------------------------------------------------ */

test('compiled schema diagnostics identify the failing keyword', () => {
  const m = loadFixture('dev'); m.status = 'unknown';
  assertInvalid(runWithManifest(m), /schema validation failed at \/status: .* \(enum\)/);
});

test('compiled schema rejects an unknown root property', () => {
  const m = loadFixture('dev'); m.unexpected_root_field = 'x';
  assertInvalid(runWithManifest(m), /schema validation failed at manifest: unexpected property is not allowed/);
});

test('schema pattern constraint is enforced by the compiled schema', () => {
  const m = loadFixture('dev'); m.integrity.manifest_sha256 = 'sha256:short';
  assertInvalid(runWithManifest(m), /schema validation failed at \/integrity\/manifest_sha256: .* \(pattern\)/);
});

test('a different full source sha is accepted when every binding is updated', () => {
  const m = loadFixture('dev');
  m.source.commit_sha = 'a'.repeat(40);
  // OCI revision must match the new source commit SHA
  m.artifacts.worker.oci_revision = 'a'.repeat(40);
  m.artifacts.container.oci_revision = 'a'.repeat(40);
  bindIdentity(m);
  assertValid(runWithManifest(m));
});

/* ------------------------------------------------------------------ *
 * B. UTC timestamps
 * ------------------------------------------------------------------ */

test('valid UTC timestamp with fractional seconds passes', () => {
  const m = loadFixture('dev');
  m.source.commit_timestamp_utc = '2026-12-01T01:44:20.123456Z';
  assertValid(runWithManifest(m));
});

const INVALID_TIMESTAMPS = [
  ['invalid calendar date', '2026-02-30T00:00:00Z'],
  ['invalid hour', '2026-12-01T25:00:00Z'],
  ['invalid minute', '2026-12-01T01:60:00Z'],
  ['invalid second', '2026-12-01T01:44:60Z'],
  ['missing UTC marker', '2026-12-01T01:44:20'],
  ['non-UTC offset', '2026-12-01T01:44:20+01:00'],
  ['invalid syntax', 'not-a-date'],
];

for (const [label, value] of INVALID_TIMESTAMPS) {
  test(`invalid UTC timestamp: ${label}`, () => {
    const m = loadFixture('dev');
    m.source.commit_timestamp_utc = value;
    assertInvalid(runWithManifest(m), /commit_timestamp_utc/);
  });
}

const UTC_EDGE_CASES = [
  {
    label: 'invalid month',
    field: 'source.commit_timestamp_utc',
    value: '2026-13-01T00:00:00Z',
    expectedPath: '/source/commit_timestamp_utc',
    keyword: 'format',
    valid: false,
  },
  {
    label: 'lowercase z',
    field: 'build.build_timestamp_utc',
    value: '2026-12-01T01:44:20z',
    expectedPath: '/build/build_timestamp_utc',
    keyword: 'pattern',
    valid: false,
  },
  {
    label: 'negative timezone offset',
    field: 'artifacts.worker.deployment_timestamp_utc',
    value: '2026-12-01T01:44:20-05:00',
    expectedPath: '/artifacts/worker/deployment_timestamp_utc',
    keyword: 'pattern',
    valid: false,
  },
  {
    label: 'valid leap-year date',
    field: 'source.commit_timestamp_utc',
    value: '2024-02-29T00:00:00Z',
    valid: true,
  },
  {
    label: 'invalid leap-year date',
    field: 'artifacts.container.build_timestamp_utc',
    value: '2025-02-29T00:00:00Z',
    expectedPath: '/artifacts/container/build_timestamp_utc',
    keyword: 'format',
    valid: false,
  },
];

for (const item of UTC_EDGE_CASES) {
  test(`UTC edge case: ${item.label}`, () => {
    const m = loadFixture('dev');
    setField(m, item.field, item.value);
    const res = runWithManifest(m, 'utc.json');
    if (item.valid) {
      assertValid(res);
      return;
    }
    assert.notEqual(res.status, 0, res.stderr);
    const output = outputOf(res);
    assert.ok(output.includes(item.expectedPath), `missing ${item.expectedPath} in diagnostic`);
    assert.match(output, new RegExp(`\\(${item.keyword}\\)`));
    assertNoOutputContains(res, [item.value]);
    assert.equal(res.before, res.after);
  });
}

/* ------------------------------------------------------------------ *
 * C. Forbidden keys and diagnostic sanitization
 * ------------------------------------------------------------------ */

const FORBIDDEN_KEY_CASES = [
  ['snake_case access token', 'access_token'],
  ['camelCase access token', 'accessToken'],
  ['PascalCase password hash', 'PasswordHash'],
  ['snake_case password hash', 'password_hash'],
  ['camelCase api key', 'apiKey'],
  ['snake_case service role key', 'service_role_key'],
  ['camelCase service role key', 'serviceRoleKey'],
  ['secret', 'secret'],
  ['snake_case private key', 'private_key'],
  ['authorization', 'authorization'],
  ['snake_case bearer token', 'bearer_token'],
  ['suffix-style api key', 'userApiKey'],
  ['suffix-style password hash', 'dbPasswordHash'],
  ['suffix-style bearer token', 'xBearerToken'],
];

for (const [label, key] of FORBIDDEN_KEY_CASES) {
  test(`forbidden key detected: ${label}`, () => {
    const m = loadFixture('dev');
    m[key] = 'sk-live-secret';
    assertInvalid(runWithManifest(m), /INVALID: forbidden credential-like field detected/);
  });
}

test('forbidden key inside a nested object is detected without path disclosure', () => {
  const m = loadFixture('dev');
  m.target.clientSecret = 'sk-live-secret';
  const res = runWithManifest(m);
  assertInvalid(res, /INVALID: forbidden credential-like field detected/);
  assertNoOutputContains(res, ['clientSecret']);
});

test('harmless similarly named fields are not rejected as forbidden keys', () => {
  const m = loadFixture('dev');
  m.tokenCount = 1;
  m.secretary = 'local';
  m.monkey = 'local';
  m.authorizationHint = 'local';
  m.passionateNote = 'local';
  const res = runWithManifest(m);
  assert.notEqual(res.status, 0);
  assert.match(outputOf(res), /unexpected property is not allowed/);
  assert.doesNotMatch(outputOf(res), /forbidden credential-like field detected/);
  assert.equal(res.before, res.after);
});

const SENSITIVE_PROPERTY_NAME_CASES = [
  ['top-level', (m) => { m.SUPER_SECRET_api_key = 'SYNTHETIC_MARKER'; }],
  ['nested object', (m) => { m.target.SUPER_SECRET_api_key = 'SYNTHETIC_MARKER'; }],
  ['array-contained object', (m) => { m.events = [{ SUPER_SECRET_api_key: 'SYNTHETIC_MARKER' }]; }],
];

for (const [label, mutate] of SENSITIVE_PROPERTY_NAME_CASES) {
  test(`forbidden diagnostic hides sensitive property name: ${label}`, () => {
    const m = loadFixture('dev');
    mutate(m);
    const res = runWithManifest(m, 'sensitive.json');
    assert.notEqual(res.status, 0, res.stderr);
    assert.equal(res.stderr.trim(), 'INVALID: forbidden credential-like field detected');
    assertNoOutputContains(res, ['SUPER_SECRET_api_key', 'SYNTHETIC_MARKER']);
    assert.equal(res.before, res.after);
  });
}

const SCHEMA_ONLY_UNKNOWN_KEYS = [
  ['plural token name', 'tokens'],
  ['plural secret name', 'secrets'],
  ['plural password name', 'passwords'],
  ['embedded access token term', 'myAccessTokenValue'],
  ['embedded api key term', 'apiKeyHeader'],
  ['Unicode homoglyph', 'access_tokеn'],
  ['tokenCount', 'tokenCount'],
  ['authorizationHint', 'authorizationHint'],
];

for (const [label, key] of SCHEMA_ONLY_UNKNOWN_KEYS) {
  test(`forbidden-key distinction: ${label} rejected by schema only`, () => {
    const m = loadFixture('dev');
    m[key] = 'SYNTHETIC_MARKER';
    const res = runWithManifest(m, 'unknown-key.json');
    assert.notEqual(res.status, 0, res.stderr);
    assert.match(outputOf(res), /schema validation failed at manifest: unexpected property is not allowed/);
    assert.doesNotMatch(outputOf(res), /forbidden credential-like field detected/);
    assertNoOutputContains(res, [key, 'SYNTHETIC_MARKER']);
    assert.equal(res.before, res.after);
  });
}

const VALID_FIELD_CASES = [
  ['signature', (m) => { m.integrity.signature = 'SIGNATURE_VALUE'; }],
  ['image_digest_sha256', (m) => { m.artifacts.container.image_digest_sha256 = 'sha256:' + 'a'.repeat(64); }],
  ['attestation_uri', (m) => { m.integrity.attestation_uri = 'file://local/fixture'; }],
];

for (const [label, mutate] of VALID_FIELD_CASES) {
  test(`valid field remains accepted: ${label}`, () => {
    const m = loadFixture('dev');
    mutate(m);
    assertValid(runWithManifest(m, 'valid-field.json'));
  });
}

/* ------------------------------------------------------------------ *
 * D. Release identity binding
 * ------------------------------------------------------------------ */

const ARTIFACTS = ['worker', 'container'];
const IDENTITY_MISMATCHES = [
  ['release ID', 'release_id', 'rel-other'],
  ['source SHA', 'source_commit_sha', 'b'.repeat(40)],
  ['environment', 'environment', 'production'],
];

for (const artifact of ARTIFACTS) {
  for (const [label, field, value] of IDENTITY_MISMATCHES) {
    test(`${artifact} ${label} mismatch rejected`, () => {
      const m = loadFixture('dev');
      m.artifacts[artifact][field] = value;
      const res = runWithManifest(m);
      assertInvalid(res, new RegExp(`artifacts[/.]${artifact}[/.]${field}|release binding`));
    });
  }
}

test('matching release identity is accepted for develop', () => {
  const m = loadFixture('dev');
  assertValid(runWithManifest(m));
});

test('matching release identity is accepted for production', () => {
  const m = loadFixture('prod');
  assertValid(runWithManifest(m));
});

const ROOT_AND_SHARED_IDENTITY_CASES = [
  {
    label: 'root release_id changed alone',
    markers: ['rel-root-only'],
    mutate: (m) => { m.release_id = 'rel-root-only'; },
  },
  {
    label: 'root release_id changed with Worker updated but Container not',
    markers: ['rel-worker-updated'],
    mutate: (m) => {
      m.release_id = 'rel-worker-updated';
      m.artifacts.worker.release_id = 'rel-worker-updated';
    },
  },
  {
    label: 'root release_id changed with Container updated but Worker not',
    markers: ['rel-container-updated'],
    mutate: (m) => {
      m.release_id = 'rel-container-updated';
      m.artifacts.container.release_id = 'rel-container-updated';
    },
  },
  {
    label: 'root source.commit_sha changed alone',
    markers: ['c'.repeat(40)],
    mutate: (m) => { m.source.commit_sha = 'c'.repeat(40); },
  },
  {
    label: 'root target.environment changed alone',
    markers: ['production'],
    mutate: (m) => { m.target.environment = 'production'; },
  },
  {
    label: 'Worker and Container release_id both changed to the same wrong value',
    markers: ['rel-both-wrong'],
    mutate: (m) => {
      m.artifacts.worker.release_id = 'rel-both-wrong';
      m.artifacts.container.release_id = 'rel-both-wrong';
    },
  },
  {
    label: 'Worker and Container source_commit_sha both changed to the same wrong value',
    markers: ['1'.repeat(40)],
    mutate: (m) => {
      m.artifacts.worker.source_commit_sha = '1'.repeat(40);
      m.artifacts.container.source_commit_sha = '1'.repeat(40);
    },
  },
  {
    label: 'Worker and Container environment both changed to the same wrong value',
    markers: ['production'],
    mutate: (m) => {
      m.artifacts.worker.environment = 'production';
      m.artifacts.container.environment = 'production';
    },
  },
];

for (const item of ROOT_AND_SHARED_IDENTITY_CASES) {
  test(`identity binding: ${item.label}`, () => {
    runIdentityCase(item.label, item.mutate, item.markers);
  });
}

/* ------------------------------------------------------------------ *
 * E. Input immutability
 * ------------------------------------------------------------------ */

test('negative validation does not mutate the supplied object', () => {
  const m = loadFixture('dev');
  m.artifacts.worker.release_id = 'rel-other';
  const snapshot = structuredClone(m);
  assertInvalid(runWithManifest(m), /release_id|release binding/);
  assert.deepEqual(m, snapshot);
});

test('file-based validation leaves the manifest file byte-identical', () => {
  const m = loadFixture('prod');
  const res = runWithManifest(m, 'unchanged.json');
  assertValid(res);
  assert.equal(res.before, res.after);
});

/* ------------------------------------------------------------------ *
 * F. Wrapper execution
 * ------------------------------------------------------------------ */

test('executable wrapper passes a valid fixture and forwards the manifest path', () => {
  const res = runWithManifest(loadFixture('dev'), 'valid manifest.json', WRAPPER);
  assertValid(res);
});

test('executable wrapper rejects an invalid fixture with safe diagnostics', () => {
  const m = loadFixture('dev');
  m.artifacts.container.release_id = 'rel-other';
  const res = runWithManifest(m, 'invalid manifest.json', WRAPPER);
  assertInvalid(res, /release_id|release binding/);
  assert.doesNotMatch(res.stderr, /rel-other/);
});
