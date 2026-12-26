import { expect, test } from '@playwright/test';

test('dashboard opens, trades the last day, shows the demo and switches theme', async ({ page }) => {
  const problems: string[] = [];
  page.on('pageerror', (e) => problems.push(e.message));
  page.on('console', (m) => m.type() === 'error' && problems.push(m.text()));

  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible();
  expect((await page.locator('#main-content').boundingBox())?.x).toBeGreaterThanOrEqual(256); // beside the side navigation
  await expect(page.getByText(/Profit is NOT guaranteed/).first()).toBeVisible();

  // the worker starts by itself and ends in a finished or already-booked state
  await expect(page.getByRole('status').filter({ hasText: /finished|already booked/ })).toBeVisible({ timeout: 45_000 });

  await page.getByRole('link', { name: 'Demo day' }).click();
  await page.getByRole('button', { name: 'Run demo day' }).click();
  await expect(page.getByRole('img', { name: 'Demo day candles' })).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText(/^BUY /)).toBeVisible();

  await page.getByRole('button', { name: 'Switch to dark theme' }).click();
  await expect(page.locator('body.theme-dark')).toHaveCount(1);

  expect(problems).toEqual([]);
});

test('on a phone-sized screen the navigation is a menu and the content uses the full width', async ({ page }) => {
  await page.setViewportSize({ width: 420, height: 800 });
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible();
  expect((await page.locator('#main-content').boundingBox())?.x).toBe(0);
  await page.getByRole('button', { name: 'Open menu' }).click();
  await page.getByRole('link', { name: 'Daily books' }).click();
  await expect(page.getByRole('heading', { name: 'Daily books' })).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
});
