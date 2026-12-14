// Shared steps for the signed-in studio specs. They need a real account on
// the target deployment (E2E_EMAIL / E2E_PASSWORD); callers skip without it.

import { expect, type Locator, type Page } from '@playwright/test';
import * as path from 'path';

export const EMAIL = process.env.E2E_EMAIL;
export const PASSWORD = process.env.E2E_PASSWORD;
export const FIXTURE_PATH = path.join(__dirname, '..', '..', 'fixtures', 'demo-audio.wav');

export async function signIn(page: Page): Promise<void> {
  await page.goto('/login');
  await page.getByText('Ingresar con Correo y Contraseña').click();
  await page.getByPlaceholder('producer@brik.audio').fill(EMAIL ?? '');
  await page.getByPlaceholder('••••••••').fill(PASSWORD ?? '');
  await page.getByRole('button', { name: /Entrar/ }).click();
  await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 30_000 });
}

/** Upload the fixture and enter the studio in manual mode; returns the project id. */
export async function createManualProject(page: Page): Promise<string> {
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

/** Soft-deletes the test project from Mis Canciones. */
export async function deleteProject(page: Page, projectId: string): Promise<void> {
  await page.getByRole('button', { name: 'Mis Canciones' }).first().click();
  const row = page.locator('li', { has: page.locator(`[data-project-id="${projectId}"]`) });
  await expect(row).toBeVisible({ timeout: 30_000 });
  await row.getByRole('button', { name: 'Eliminar proyecto' }).click();
  await page.getByRole('button', { name: 'Eliminar', exact: true }).click();
  await expect(row).toHaveCount(0, { timeout: 30_000 });
}

/** True when nothing on the page is wider than the screen. */
export const noHorizontalOverflow = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1);

export async function box(locator: Locator) {
  const b = await locator.boundingBox();
  if (!b) throw new Error('element has no box (not rendered)');
  return b;
}
