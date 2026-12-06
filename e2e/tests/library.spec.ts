// library.spec.ts
// Bloque 4B U1: a signed-in user opens the library from the studio header
// and from /upload, sees the project with its date and status, and goes back
// to it. The test deletes the project it created (soft delete) at the end.
//
// Needs a real account on the target deployment:
//   E2E_BASE_URL=https://<preview>  E2E_EMAIL=...  E2E_PASSWORD=...
//   npx playwright test --config=e2e/playwright.config.ts library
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

/** Upload the fixture and enter the studio in manual mode; returns the project id. */
async function createProject(page: Page): Promise<string> {
  await page.goto('/upload');
  await page.locator('input[type="file"]').first().setInputFiles(FIXTURE_PATH);
  const manual = page.getByText('Continuar al Estudio en Modo Manual');
  await manual.waitFor({ timeout: 180_000 });
  const anyway = page.getByRole('button', { name: /Procesar de todas formas/ });
  if (await anyway.isVisible().catch(() => false)) await anyway.click();
  await manual.click();
  await page.waitForURL(/\/mezclas\?.*project=/, { timeout: 60_000 });
  return new URL(page.url()).searchParams.get('project') ?? '';
}

function projectRow(page: Page, projectId: string) {
  return page.locator('li', { has: page.locator(`[data-project-id="${projectId}"]`) });
}

// The selectors are the Spanish copy; the app follows navigator.language.
// No trace or video: they would record the password typed at sign-in.
test.use({ locale: 'es-ES', trace: 'off', video: 'off', screenshot: 'off' });

test.describe('Library by projects', () => {
  test.skip(!EMAIL || !PASSWORD, 'needs E2E_EMAIL and E2E_PASSWORD');
  test.describe.configure({ mode: 'serial', timeout: 300_000 });

  test.beforeAll(() => {
    if (!fs.existsSync(FIXTURE_PATH)) execSync(`${process.env.PYTHON ?? 'python'} "${GENERATOR}"`, { stdio: 'inherit' });
  });

  test('opens the library from the studio header and /upload and returns to a project', async ({ page }) => {
    await signIn(page);
    const projectId = await createProject(page);
    expect(projectId).not.toBe('');

    // From the studio header.
    await page.getByRole('button', { name: 'Mis Canciones' }).first().click();
    const row = projectRow(page, projectId);
    await expect(row).toBeVisible({ timeout: 30_000 });
    await expect(row).toContainText('Original');
    await expect(row).toContainText(/\d{1,2}/); // its date

    // From /upload, then back to the project.
    await page.goto('/upload');
    await page.getByRole('button', { name: 'Mis Canciones' }).first().click();
    const again = projectRow(page, projectId);
    await expect(again).toBeVisible({ timeout: 30_000 });
    await again.locator(`[data-project-id="${projectId}"]`).click();
    await page.waitForURL(new RegExp(`/mezclas\\?.*project=${projectId}`), { timeout: 60_000 });

    // Clean up: delete the project from the library.
    await page.getByRole('button', { name: 'Mis Canciones' }).first().click();
    const last = projectRow(page, projectId);
    await last.getByRole('button', { name: 'Eliminar proyecto' }).click();
    await page.getByRole('button', { name: 'Eliminar', exact: true }).click();
    await expect(projectRow(page, projectId)).toHaveCount(0, { timeout: 30_000 });
  });
});
