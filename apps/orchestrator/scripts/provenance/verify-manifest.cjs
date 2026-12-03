#!/usr/bin/env node
'use strict';

const fs = require('fs');
const path = require('path');
const Ajv2020Raw = require('ajv/dist/2020');
const addFormatsRaw = require('ajv-formats');

const Ajv2020 = Ajv2020Raw.default || Ajv2020Raw;
const addFormats = addFormatsRaw.default || addFormatsRaw;

const SCHEMA_PATH = path.resolve(__dirname, '../../provenance/schema.v1.json');

/*
 * Security-oriented key inspection, kept separate from JSON Schema validation.
 *
 * Normalization policy: a key is lower-cased and every character outside
 * [a-z0-9] is removed. This maps snake_case, kebab-case, camelCase and
 * PascalCase spellings of the same credential name onto one token, e.g.
 * access_token, access-token, accessToken and AccessToken all become
 * "accesstoken".
 *
 * Matching policy: a key is forbidden when its normalized form is exactly one
 * of EXACT_TOKENS, or ends with one of SUFFIX_TOKENS. Suffix matching is limited
 * to credential-like tokens; bare fragments such as "key" or "id" are
 * intentionally absent so harmless names like "monkey", "tokenCount" or
 * "secretary" are not rejected. Diagnostics are generic: neither key names nor
 * values are emitted.
 */
const EXACT_TOKENS = [
  ['password', 'password'],
  ['passwd', 'password'],
  ['pwd', 'password'],
  ['passwordhash', 'password hash'],
  ['token', 'token'],
  ['accesstoken', 'access token'],
  ['refreshtoken', 'refresh token'],
  ['idtoken', 'id token'],
  ['bearertoken', 'bearer token'],
  ['bearer', 'bearer token'],
  ['apikey', 'api key'],
  ['servicerolekey', 'service role key'],
  ['secret', 'secret'],
  ['clientsecret', 'client secret'],
  ['secretvalue', 'secret'],
  ['privatekey', 'private key'],
  ['authorization', 'authorization'],
  ['supabasekey', 'supabase credential'],
  ['supabaseservicekey', 'supabase credential'],
  ['r2key', 'r2 object key'],
  ['r2objectkey', 'r2 object key'],
  ['objectkey', 'r2 object key'],
  ['customerid', 'customer identifier'],
  ['customeridentifier', 'customer identifier'],
  ['audiofilekey', 'audio/media identifier'],
  ['audioobjectkey', 'audio/media identifier'],
  ['mediafilekey', 'audio/media identifier'],
  ['mediaobjectkey', 'audio/media identifier'],
  ['durableobjectstoragekey', 'durable object storage key'],
  ['dostoragekey', 'durable object storage key'],
];

const SUFFIX_TOKENS = [
  ['passwordhash', 'password hash'],
  ['password', 'password'],
  ['accesstoken', 'access token'],
  ['refreshtoken', 'refresh token'],
  ['idtoken', 'id token'],
  ['bearertoken', 'bearer token'],
  ['token', 'token'],
  ['apikey', 'api key'],
  ['servicerolekey', 'service role key'],
  ['privatekey', 'private key'],
  ['clientsecret', 'client secret'],
  ['secret', 'secret'],
  ['authorization', 'authorization'],
  ['servicerole', 'service role key'],
  ['supabasekey', 'supabase credential'],
  ['r2objectkey', 'r2 object key'],
  ['customeridentifier', 'customer identifier'],
  ['customerid', 'customer identifier'],
];

function isObject(v) {
  return v !== null && typeof v === 'object' && !Array.isArray(v);
}

function fail(msg) {
  process.stderr.write(`INVALID: ${msg}\n`);
  process.exit(1);
}

function readJson(filePath, label) {
  let raw;
  try {
    raw = fs.readFileSync(filePath, 'utf8');
  } catch {
    fail(`${label} cannot be read`);
  }
  // Parser diagnostics can quote source text, so they are never forwarded.
  try {
    return JSON.parse(raw);
  } catch {
    fail(`${label} is malformed JSON`);
  }
}

function normalizeKey(key) {
  return String(key).toLowerCase().replace(/[^a-z0-9]/g, '');
}

function forbiddenLabel(key) {
  const normalized = normalizeKey(key);
  for (const [token, label] of EXACT_TOKENS) {
    if (normalized === token) return label;
  }
  for (const [token, label] of SUFFIX_TOKENS) {
    if (normalized.endsWith(token)) return label;
  }
  return null;
}

function checkForbidden(value, pth) {
  if (Array.isArray(value)) {
    value.forEach((item, index) => checkForbidden(item, `${pth}[${index}]`));
    return;
  }
  if (!isObject(value)) return;
  for (const [key, child] of Object.entries(value)) {
    const next = `${pth}.${key}`;
    if (forbiddenLabel(key)) fail('forbidden credential-like field detected');
    checkForbidden(child, next);
  }
}

function compileSchema() {
  const schema = readJson(SCHEMA_PATH, 'schema');
  const ajv = new Ajv2020({ allErrors: true, $data: true });
  addFormats(ajv);
  try {
    return ajv.compile(schema);
  } catch {
    fail('schema compilation failed');
  }
}

function schemaErrorText(error) {
  if (error.keyword === 'additionalProperties') return 'unexpected property is not allowed';
  return error.message;
}

function validateAgainstSchema(manifest) {
  const validate = compileSchema();
  if (validate(manifest)) return;
  // Error params and instance data are deliberately excluded. Only the
  // instance path, keyword and Ajv message are emitted.
  for (const error of validate.errors) {
    const where = error.instancePath || 'manifest';
    process.stderr.write(
      `INVALID: schema validation failed at ${where}: ${schemaErrorText(error)} (${error.keyword})\n`,
    );
  }
  process.exit(1);
}

/*
 * Semantic equality layer. The JSON Schema already asserts these identity
 * equalities with $data; this check is retained as a separate, readable
 * consistency pass and preserves the build_id relationship diagnostic.
 */
function validateSemanticBindings(manifest) {
  const releaseId = manifest.release_id;
  const sourceSha = manifest.source.commit_sha;
  const environment = manifest.target.environment;
  const buildId = manifest.build.build_id;
  if (!releaseId || !sourceSha || !environment) fail('missing release binding fields');

  for (const [name, artifact] of [
    ['worker', manifest.artifacts.worker],
    ['container', manifest.artifacts.container],
  ]) {
    if (!isObject(artifact)) continue;
    if (artifact.release_id !== releaseId) {
      fail(`release binding mismatch: artifacts.${name}.release_id must equal release_id`);
    }
    if (artifact.source_commit_sha !== sourceSha) {
      fail(`release binding mismatch: artifacts.${name}.source_commit_sha must equal source.commit_sha`);
    }
    if (artifact.environment !== environment) {
      fail(`release binding mismatch: artifacts.${name}.environment must equal target.environment`);
    }
    // OCI revision must match root source commit SHA
    if (artifact.oci_revision && artifact.oci_revision !== sourceSha) {
      fail(`oci revision mismatch: artifacts.${name}.oci_revision must equal source.commit_sha`);
    }
    // OCI source must be a Git HTTPS SSH URL
    if (artifact.oci_source) {
      const src = artifact.oci_source;
      if (!(src.startsWith('https://') || src.startsWith('ssh://') || src.startsWith('git@'))) {
        fail(`oci source must be a valid Git URL; got: ${src}`);
      }
    }
  }

  if (manifest.artifacts.container.build_id !== buildId) {
    fail('artifacts.container.build_id must match build.build_id');
  }

  // OCI consistency: container oci_revision must match source commit SHA
  if (manifest.artifacts.container.oci_revision && 
      manifest.artifacts.container.oci_revision !== sourceSha) {
    fail('container oci_revision must match source.commit_sha');
  }
  // OCI consistency: worker oci_revision must match source commit SHA
  if (manifest.artifacts.worker.oci_revision && 
      manifest.artifacts.worker.oci_revision !== sourceSha) {
    fail('worker oci_revision must match source.commit_sha');
  }
  // OCI consistency: container oci_created must be present when image_digest_sha256 is present
  if (manifest.artifacts.container.image_digest_sha256 && 
      !manifest.artifacts.container.oci_created) {
    fail('container oci_created must be present when image_digest_sha256 is present');
  }
  // OCI consistency: worker oci_created must be present when oci_revision is present
  if (manifest.artifacts.worker.oci_revision && 
      !manifest.artifacts.worker.oci_created) {
    fail('worker oci_created must be present when oci_revision is present');
  }
}

function main() {
  const input = process.argv[2];
  if (!input || input === '--help' || input === '-h') {
    process.stdout.write('Usage: verify-manifest <manifest.json>\n');
    process.exit(input ? 0 : 1);
  }
  const manifestPath = path.resolve(process.cwd(), input);
  const manifest = readJson(manifestPath, 'manifest');
  if (!isObject(manifest)) fail('manifest must be a JSON object');
  checkForbidden(manifest, 'manifest');
  validateAgainstSchema(manifest);
  validateSemanticBindings(manifest);
  process.stdout.write('VALID: The manifest passed local structural and semantic validation.\n');
  process.stdout.write('NOTICE: The manifest is not cryptographically verified.\n');
  process.stdout.write('NOTICE: The manifest does NOT independently prove hosted deployment provenance.\n');
}

main();
