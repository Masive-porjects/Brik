// desktop-shell.spec.ts
// Mobile shell S1: with NEXT_PUBLIC_MOBILE_SHELL=1 the desktop studio keeps
// its dock and floating Entrega; the mobile bar never shows. The test attaches
// a 1440x900 screenshot of the studio ("after") to the report, to compare by
// eye with a capture of a build without the shell ("before").
//
// Needs a real account on the target deployment (skipped otherwise):
//   E2E_BASE_URL=https://<deploy> E2E_EMAIL=... E2E_PASSWORD=...
//   npx playwright test --config=e2e/playwright.config.ts --project=chromium desktop-shell

import { test, expect } from '@playwright/test';
import { EMAIL, PASSWORD, createManualProject, deleteProject, noHorizontalOverflow, signIn } from './support/studio';

// No trace or video: they would record the password typed at sign-in.
test.use({ locale: 'es-ES', viewport: { width: 1440, height: 900 }, trace: 'off', video: 'off', screenshot: 'off' });

test.describe('Desktop studio with the mobile shell flag', () => {
  test.skip(!EMAIL || !PASSWORD, 'needs E2E_EMAIL and E2E_PASSWORD');
  test.describe.configure({ mode: 'serial', timeout: 300_000 });

  test('keeps the dock and the floating Entrega, no mobile bar', async ({ page }, testInfo) => {
    await signIn(page);
    const projectId = await createManualProject(page);

    const dock = page.getByRole('navigation', { name: 'Módulos del estudio' });
    await expect(dock).toBeVisible({ timeout: 60_000 });
    await expect(page.getByTestId('mobile-bottom-bar')).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Entrega', exact: true })).toBeVisible();
    await expect(page.locator('html')).not.toHaveAttribute('data-mobile-shell', 'on');
    expect(await noHorizontalOverflow(page)).toBe(true);

    await testInfo.attach('studio-desktop-1440x900', {
      body: await page.screenshot({ fullPage: false }),
      contentType: 'image/png',
    });

    await deleteProject(page, projectId);
  });
});
