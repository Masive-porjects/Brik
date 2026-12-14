// mobile.spec.ts
// Bloque 5B (R3): the studio on iPhone 15 and iPhone SE (WebKit).
//
// Public part (no account): landing and login fit the screen, and the landing
// A/B player starts its AudioContext only on a tap (iOS rule).
// Signed-in part (needs E2E_EMAIL / E2E_PASSWORD, skipped otherwise): upload →
// Brik card as a bottom sheet (title visible, expandable, closable) → approve
// → compare → Mis Canciones, with the dock inside the screen.
//
// Needs WebKit once (npx playwright install webkit). Then, from apps/studio:
//   E2E_BASE_URL=https://<preview> [E2E_EMAIL=... E2E_PASSWORD=...] npm run e2e:mobile

import { test, expect, type Page } from '@playwright/test';
import * as path from 'path';
import { box, createManualProject, deleteProject } from './support/studio';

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

// S8 (mobile shell): the landing install section and /instalar, signed out.
test.describe('Install the app from a phone', () => {
  test('the landing offers the install steps instead of a QR', async ({ page }) => {
    await page.goto('/');
    const section = page.locator('#instalar-app');
    await section.scrollIntoViewIfNeeded();
    await expect(section.getByRole('heading', { name: 'Instala BrikMaster en tu celular' })).toBeVisible();
    // Nobody scans their own screen: no QR on a phone.
    await expect(section.getByRole('img', { name: /Código QR/ })).toHaveCount(0);
    const howTo = section.getByRole('link', { name: 'Ver cómo instalar' });
    await expect(howTo).toHaveAttribute('href', '/instalar');
    expect((await box(howTo)).height).toBeGreaterThanOrEqual(44);
    expect(await noHorizontalOverflow(page)).toBe(true);
  });

  test('/instalar opens signed out and shows the iPhone steps on one screen', async ({ page }) => {
    await page.goto('/instalar');
    expect(new URL(page.url()).pathname).toBe('/instalar');
    await expect(page.getByRole('heading', { name: 'Instala BrikMaster' })).toBeVisible();
    // WebKit on an iPhone has no install prompt API: Share → Add to Home Screen.
    await expect(page.getByText('Toca Compartir en la barra de Safari.')).toBeVisible();
    await expect(page.getByText('Elige «Agregar a inicio» y confirma.')).toBeVisible();
    await expect(page.getByRole('link', { name: /Ir al estudio/ })).toHaveAttribute('href', '/upload');
    expect(await noHorizontalOverflow(page)).toBe(true);
    expect(await page.evaluate(() => document.documentElement.scrollHeight <= window.innerHeight + 1)).toBe(true);
  });
});

// S1–S6 (mobile shell): the studio on a phone. The target must be built with
// NEXT_PUBLIC_MOBILE_SHELL=1 (production is); a local dev server is not
// unless apps/studio/.env.local sets it.
const FLOW_BUTTONS = /^(←\s*)?(Masterizar|Cancelar mezcla|Volver al flujo principal|Procesar con este preset)$/;

/**
 * Checks the flow buttons on the current screen: none overlaps another
 * (measured together, in one scroll state) and each, scrolled into view,
 * ends above the bar and inside the screen. Returns how many it checked.
 */
async function checkFlowButtons(page: Page, barTop: number, screenWidth: number): Promise<number> {
  const buttons = [];
  for (const button of await page.getByRole('button', { name: FLOW_BUTTONS }).all()) {
    if (await button.isVisible()) buttons.push(button);
  }
  const named = await Promise.all(
    buttons.map(async (b) => ({ name: (await b.textContent())?.trim() ?? '', box: await box(b) })),
  );
  for (let i = 0; i < named.length; i++) {
    for (let j = i + 1; j < named.length; j++) {
      const a = named[i].box;
      const c = named[j].box;
      const overlap = a.x < c.x + c.width && c.x < a.x + a.width && a.y < c.y + c.height && c.y < a.y + a.height;
      expect(overlap, `${named[i].name} overlaps ${named[j].name}`).toBe(false);
    }
  }
  for (const [i, button] of buttons.entries()) {
    // scrollIntoViewIfNeeded does nothing while the button is partly visible,
    // even behind the fixed bar. Ask for the centre instead: the scroll stops
    // at the end of its column, so a button still under the bar means the
    // column lacks bottom clearance and the user cannot reach it.
    await button.evaluate((el) => el.scrollIntoView({ block: 'center', behavior: 'instant' }));
    const b = await box(button);
    expect(b.y + b.height, `${named[i].name} is covered by the bar`).toBeLessThanOrEqual(barTop + 1);
    expect(b.x + b.width, `${named[i].name} is wider than the screen`).toBeLessThanOrEqual(screenWidth + 1);
  }
  return buttons.length;
}

test.describe('Mobile shell in the studio (signed in)', () => {
  test.skip(!EMAIL || !PASSWORD, 'needs E2E_EMAIL and E2E_PASSWORD');
  test.describe.configure({ mode: 'serial', timeout: 600_000 });

  test('56px bar, Entrega inside it, flow buttons clear of each other and of the bar', async ({ page }) => {
    await signIn(page);
    const projectId = await createManualProject(page);

    // S1/S2: the bar replaces the dock and is 56px plus the safe area.
    const bar = page.getByTestId('mobile-bottom-bar');
    await expect(bar, 'the target must be built with NEXT_PUBLIC_MOBILE_SHELL=1').toBeVisible({ timeout: 60_000 });
    const safeArea = await bar.evaluate((el) => parseFloat(getComputedStyle(el).paddingBottom) || 0);
    const barBox = await box(bar);
    const viewport = page.viewportSize()!;
    expect(barBox.height).toBeLessThanOrEqual(56 + safeArea + 1);
    expect(Math.round(barBox.y + barBox.height)).toBe(viewport.height);
    for (const item of await bar.getByRole('button').all()) {
      const b = await box(item);
      expect(b.height).toBeGreaterThanOrEqual(44);
      expect(b.width).toBeGreaterThanOrEqual(44);
    }

    // S3: Entrega lives only in the bar (no floating button over the content).
    const entrega = page.getByRole('button', { name: 'Entrega', exact: true });
    await expect(entrega).toHaveCount(1);
    await expect(bar.getByTestId('bottom-bar-delivery')).toBeVisible();
    await bar.getByTestId('bottom-bar-delivery').click();
    const sheet = page.getByRole('dialog', { name: 'Configuración de entrega' });
    await expect(sheet).toBeVisible();
    const sheetBox = await box(sheet);
    expect(sheetBox.y).toBeGreaterThanOrEqual(0);
    await bar.getByTestId('bottom-bar-delivery').click();
    await expect(sheet).toHaveCount(0);

    // S6: flow buttons stack without overlapping and end above the bar.
    let checked = await checkFlowButtons(page, barBox.y, viewport.width);
    const mixTab = bar.getByRole('button', { name: 'Mezcla', exact: true });
    if (await mixTab.isVisible().catch(() => false)) {
      await mixTab.click();
      checked += await checkFlowButtons(page, barBox.y, viewport.width);
    }
    expect(checked, 'no flow button found on the studio screens').toBeGreaterThan(0);
    expect(await noHorizontalOverflow(page)).toBe(true);

    await deleteProject(page, projectId);
  });
});
