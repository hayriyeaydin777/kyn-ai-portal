import { expect, test } from '@playwright/test';

test('home redirects to the AI workspace', async ({ page }) => {
	await page.goto('/');
	await expect(page).toHaveURL('/workspace');
	await expect(
		page.getByRole('heading', { level: 1, name: 'AI Workspace', exact: true })
	).toBeVisible();
});
