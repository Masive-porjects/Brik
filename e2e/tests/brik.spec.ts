// brik.spec.ts
// Bloque 5 (R7): upload → "Brik IA te recomienda" → see the proposal →
// Approve → result → compare (loudness matched) → reopen the project from the
// library and see the saved proposal. The test deletes the project it created
// (soft delete) at the end.
//
// Needs a real account on a deployment where BRIK_AI_RECOMMEND is on:
//   E2E_BASE_URL=https://<preview>  E2E_EMAIL=...  E2E_PASSWORD=...
//   npx playwright test --config=e2e/playwright.config.ts brik
// Without E2E_EMAIL / E2E_PASSWORD the test is skipped.

import { test, expect, type Page } from '@playwright/test';
import { execSync } from 'child_process';
import * as fs from 'fs';
import * as path from 'path';

const EMAIL = process.env.E2E_EMAIL;
const PASSWORD = process.env.E2E_PASSWORD;
const FIXTURE_PATH = path.join(__dirname, '..', 'fixtures', 'demo-audio.wav');
const GENERATOR = path.join(__dirname, '..', 'fixtures', 'generate_demo_fixture.py');

async function signIn(page: Page): Promise<void> {
  await page.goto('/login');
  await page.getByText('Ingresar con Correo y Contraseña').click();
  await page.getByPlaceholder('producer@brik.audio').fill(EMAIL ?? '');
  await page.getByPlaceholder('••••••••').fill(PASSWORD ?? '');
  await page.getByRole('button', { name: /Entrar/ }).click();
  await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 30_000 });
}

function projectRow(page: Page, projectId: string) {
  return page.locator('li', { has: page.locator(`[data-project-id="${projectId}"]`) });
}

// The selectors are the Spanish copy; the app follows navigator.language.
// No trace or video: they would record the password typed at sign-in.
test.use({ locale: 'es-ES', trace: 'off', video: 'off', screenshot: 'off' });

test.describe('Brik IA recomienda, tú apruebas', () => {
  test.skip(!EMAIL || !PASSWORD, 'needs E2E_EMAIL and E2E_PASSWORD');
  test.describe.configure({ mode: 'serial', timeout: 600_000 });

  test.beforeAll(() => {
    if (!fs.existsSync(FIXTURE_PATH)) execSync(`${process.env.PYTHON ?? 'python'} "${GENERATOR}"`, { stdio: 'inherit' });
  });

  test('proposes, runs only after approval, compares and keeps the proposal', async ({ page }) => {
    await signIn(page);

    // Upload, then choose "Brik IA te recomienda" in the mode window.
    await page.goto('/upload');
    await page.locator('input[type="file"]').first().setInputFiles(FIXTURE_PATH);
    const brikOption = page.getByText('Brik IA te recomienda');
    await brikOption.waitFor({ timeout: 180_000 });
    const anyway = page.getByRole('button', { name: /Procesar de todas formas/ });
    if (await anyway.isVisible().catch(() => false)) await anyway.click();
    await brikOption.click();
    await page.getByRole('button', { name: 'Ver la recomendación de Brik IA' }).click();
    await page.waitForURL(/\/mezclas\?.*project=/, { timeout: 60_000 });
    const projectId = new URL(page.url()).searchParams.get('project') ?? '';
    expect(projectId).not.toBe('');

    // The proposal, with its reasons; nothing has run yet.
    const card = page.getByTestId('brik-card');
    await expect(card.getByTestId('brik-summary')).toBeVisible({ timeout: 180_000 });
    await expect(card).toContainText('Master:');
    await expect(card).toContainText('LUFS');
    await expect(card.getByTestId('brik-result')).toHaveCount(0);

    // Approve: the DSP runs what was proposed and the result is kept.
    await card.getByRole('button', { name: 'Aprobar' }).click();
    await expect(card.getByTestId('brik-result')).toBeVisible({ timeout: 480_000 });
    await expect(card.getByTestId('brik-decision')).toContainText(/aprobada/i);

    // Compare with the loudness matched.
    await card.getByRole('button', { name: /Comparar/ }).click();
    await expect(page.getByTestId('player-match-loudness')).toHaveAttribute('aria-pressed', 'true');

    // Reopen the project from the library: the saved proposal is there.
    await page.getByRole('button', { name: 'Mis Canciones' }).first().click();
    const row = projectRow(page, projectId);
    await expect(row).toBeVisible({ timeout: 30_000 });
    await expect(row.getByTestId('library-brik')).toContainText(/Brik IA: .+ · aprobada/);
    await page.goto('/upload');
    await page.getByRole('button', { name: 'Mis Canciones' }).first().click();
    await projectRow(page, projectId).locator(`[data-project-id="${projectId}"]`).click();
    await page.waitForURL(new RegExp(`/mezclas\\?.*project=${projectId}`), { timeout: 60_000 });
    const reopened = page.getByTestId('brik-card');
    await expect(reopened.getByTestId('brik-result')).toBeVisible({ timeout: 120_000 });
    await expect(reopened.getByTestId('brik-decision')).toContainText(/aprobada/i);

    // Clean up: delete the project from the library.
    await page.getByRole('button', { name: 'Mis Canciones' }).first().click();
    const last = projectRow(page, projectId);
    await last.getByRole('button', { name: 'Eliminar proyecto' }).click();
    await page.getByRole('button', { name: 'Eliminar', exact: true }).click();
    await expect(projectRow(page, projectId)).toHaveCount(0, { timeout: 30_000 });
  });
});
