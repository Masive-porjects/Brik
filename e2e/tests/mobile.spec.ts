// mobile.spec.ts
// Bloque 5B (R3): the studio on iPhone 15 and iPhone SE (WebKit).
//
// Public part (no account): landing and login fit the screen, and the landing
// A/B player starts its AudioContext only on a tap (iOS rule).
// Signed-in part (needs E2E_EMAIL / E2E_PASSWORD, skipped otherwise): upload →
// Brik card as a bottom sheet (title visible, expandable, closable) → approve
// → compare → Mis Canciones, with the dock inside the screen.
//
//   E2E_BASE_URL=https://<preview> [E2E_EMAIL=... E2E_PASSWORD=...] \
//   npx playwright test --config=e2e/playwright.config.ts --project=iphone-15 --project=iphone-se mobile

import { test, expect, type Page } from '@playwright/test';
import * as path from 'path';

const EMAIL = process.env.E2E_EMAIL;
const PASSWORD = process.env.E2E_PASSWORD;
const FIXTURE_PATH = path.join(__dirname, '..', 'fixtures', 'demo-audio.wav');

// The selectors are the Spanish copy. No trace or video: they would record
// the password typed at sign-in.
test.use({ locale: 'es-ES', trace: 'off', video: 'off', screenshot: 'off' });

/** Records every AudioContext the page creates and its state over time. */
async function watchAudioContexts(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const w = window as unknown as {
      AudioContext?: typeof AudioContext;
      webkitAudioContext?: typeof AudioContext;
      __audioContexts: AudioContext[];
    };
    w.__audioContexts = [];
    const Base = w.AudioContext ?? w.webkitAudioContext;
    if (!Base) return;
    class Tracked extends Base {
      constructor(options?: AudioContextOptions) {
        super(options);
        w.__audioContexts.push(this);
      }
    }
    w.AudioContext = Tracked;
    w.webkitAudioContext = Tracked;
  });
}

const audioStates = (page: Page) =>
  page.evaluate(() =>
    (window as unknown as { __audioContexts: AudioContext[] }).__audioContexts.map((c) => c.state),
  );

/** True when nothing on the page is wider than the screen. */
const noHorizontalOverflow = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1);

async function insideViewport(page: Page, selector: ReturnType<Page['locator']>): Promise<boolean> {
  const box = await selector.boundingBox();
  const vp = page.viewportSize();
  if (!box || !vp) return false;
  return box.x >= -1 && box.y >= -1 && box.x + box.width <= vp.width + 1 && box.y + box.height <= vp.height + 1;
}

test.describe('Public pages on a phone', () => {
  test('landing and login fit the screen', async ({ page }) => {
    await page.goto('/');
    await expect(page.locator('body')).toBeVisible();
    expect(await noHorizontalOverflow(page)).toBe(true);

    await page.goto('/login');
    await expect(page.getByText('Ingresar con Correo y Contraseña')).toBeVisible();
    expect(await noHorizontalOverflow(page)).toBe(true);
  });

  test('the landing A/B player starts audio only on a tap', async ({ page }) => {
    await watchAudioContexts(page);
    await page.goto('/');
    // Playwright's WebKit build for Windows ships without Web Audio; this
    // check needs WebKit on macOS or a real iPhone.
    const hasWebAudio = await page.evaluate(() => 'AudioContext' in window || 'webkitAudioContext' in window);
    test.skip(!hasWebAudio, 'this WebKit build has no Web Audio (Windows)');
    const play = page.getByRole('button', { name: 'Reproducir' }).first();
    await play.scrollIntoViewIfNeeded();
    await expect(play).toBeVisible();

    // Before the tap: no running context (iOS would block it anyway).
    expect((await audioStates(page)).filter((s) => s === 'running')).toHaveLength(0);

    await play.tap();
    await expect.poll(() => audioStates(page), { timeout: 15_000 }).toContain('running');
  });
});

async function signIn(page: Page): Promise<void> {
  await page.goto('/login');
  await page.getByText('Ingresar con Correo y Contraseña').click();
  await page.getByPlaceholder('producer@brik.audio').fill(EMAIL ?? '');
  await page.getByPlaceholder('••••••••').fill(PASSWORD ?? '');
  await page.getByRole('button', { name: /Entrar/ }).click();
  await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 30_000 });
}

test.describe('Signed-in flow on a phone', () => {
  test.skip(!EMAIL || !PASSWORD, 'needs E2E_EMAIL and E2E_PASSWORD');
  test.describe.configure({ mode: 'serial', timeout: 600_000 });

  test('upload → Brik sheet → approve → compare → Mis Canciones', async ({ page }) => {
    await watchAudioContexts(page);
    await signIn(page);

    await page.goto('/upload');
    expect(await noHorizontalOverflow(page)).toBe(true);
    await page.locator('input[type="file"]').first().setInputFiles(FIXTURE_PATH);
    const brikOption = page.getByText('Brik IA te recomienda');
    await brikOption.waitFor({ timeout: 180_000 });
    const anyway = page.getByRole('button', { name: /Procesar de todas formas/ });
    if (await anyway.isVisible().catch(() => false)) await anyway.click();
    await brikOption.click();
    await page.getByRole('button', { name: 'Ver la recomendación de Brik IA' }).click();
    await page.waitForURL(/\/mezclas\?.*project=/, { timeout: 60_000 });
    const projectId = new URL(page.url()).searchParams.get('project') ?? '';

    // R1: a bottom sheet, its title on screen, nothing wider than the phone.
    const card = page.getByTestId('brik-card');
    await expect(card.getByTestId('brik-summary')).toBeVisible({ timeout: 180_000 });
    await expect(page.locator('#brik-card-title')).toBeInViewport();
    expect(await insideViewport(page, card)).toBe(true);
    expect(await noHorizontalOverflow(page)).toBe(true);
    await card.getByRole('button', { name: 'Expandir la propuesta' }).tap();
    await expect(card).toHaveAttribute('data-expanded', 'true');
    expect(await insideViewport(page, card)).toBe(true);
    await card.getByRole('button', { name: 'Reducir la propuesta' }).tap();

    // No audio before a gesture.
    expect((await audioStates(page)).filter((s) => s === 'running')).toHaveLength(0);

    // Approve and compare.
    await card.getByRole('button', { name: 'Aprobar' }).tap();
    await expect(card.getByTestId('brik-result')).toBeVisible({ timeout: 480_000 });
    await card.getByRole('button', { name: /Comparar/ }).tap();
    await expect(page.getByTestId('player-match-loudness')).toHaveAttribute('aria-pressed', 'true');

    // Close the sheet: the dock is inside the screen.
    await card.getByRole('button', { name: /Cerrar/ }).first().tap();
    const dock = page.getByRole('navigation', { name: 'Módulos del estudio' });
    await expect(dock).toBeVisible();
    expect(await insideViewport(page, dock)).toBe(true);

    // Mis Canciones, then delete the test project.
    await page.getByRole('button', { name: 'Mis Canciones' }).first().tap();
    const row = page.locator('li', { has: page.locator(`[data-project-id="${projectId}"]`) });
    await expect(row).toBeVisible({ timeout: 30_000 });
    expect(await noHorizontalOverflow(page)).toBe(true);
    await row.getByRole('button', { name: 'Eliminar proyecto' }).tap();
    await page.getByRole('button', { name: 'Eliminar', exact: true }).tap();
    await expect(row).toHaveCount(0, { timeout: 30_000 });
  });
});
