#!/usr/bin/env node
// Deploy guard for the orchestrator Worker.
//
//   node scripts/deploy-guard.mjs bare  -> always refuses (a bare
//       `wrangler deploy` targets the top-level config, which is PRODUCTION)
//   node scripts/deploy-guard.mjs prod  -> asks the operator to type the
//       production Worker name; succeeds only on an exact match
//
// Non-interactive runs (CI, agents) must set CONFIRM_PROD_DEPLOY to the
// Worker name explicitly. See docs/recovery/decisions.md.
import { createInterface } from "node:readline/promises";
import { stdin, stdout, exit, argv, env } from "node:process";

const PROD_WORKER = "waveai-orchestrator";
const mode = argv[2];

if (mode === "bare") {
  console.error(
    "Refusing to run a bare `wrangler deploy`: it deploys to PRODUCTION.\n" +
      "Use `npm run deploy:develop` or `npm run deploy:prod`.",
  );
  exit(1);
}

if (mode !== "prod") {
  console.error(`Unknown mode "${mode}". Expected "bare" or "prod".`);
  exit(2);
}

if (env.CONFIRM_PROD_DEPLOY === PROD_WORKER) {
  exit(0);
}

if (!stdin.isTTY) {
  console.error(
    `Production deploy needs explicit confirmation: set CONFIRM_PROD_DEPLOY=${PROD_WORKER}.`,
  );
  exit(1);
}

const rl = createInterface({ input: stdin, output: stdout });
const typed = await rl.question(
  `You are about to deploy to PRODUCTION (${PROD_WORKER}).\n` +
    `Type the Worker name to continue: `,
);
rl.close();

if (typed.trim() !== PROD_WORKER) {
  console.error("Confirmation did not match. Nothing was deployed.");
  exit(1);
}
