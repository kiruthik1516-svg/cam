import { test, expect } from '@playwright/test'
import path from 'node:path'

const SHOT_DIR = process.env.E2E_SHOT_DIR || path.join(process.cwd(), 'test-results', 'screenshots')

test.describe('Sentinel Console Full UI E2E', () => {
  test('login page renders cleanly and auth guard protects API', async ({ page, request }) => {
    const backendUrl = process.env.E2E_BACKEND_URL || 'http://127.0.0.1:1223'
    const health = await request.get(`${backendUrl}/health`)
    expect(health.ok()).toBeTruthy()
    expect((await health.json()).status).toBe('ok')

    const unauth = await request.get('/api/alerts')
    expect(unauth.status()).toBe(401)

    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto('/login')
    await expect(page.getByText('SENTINEL')).toBeVisible()
    await expect(page.locator('#username')).toBeVisible()
    await expect(page.locator('#password')).toBeVisible()
    await expect(page.getByRole('button', { name: /Establish Enterprise Connection/i })).toBeVisible()
    await page.screenshot({ path: path.join(SHOT_DIR, '01_login.png'), fullPage: false })
  })

  test('authenticated admin navigates all 4 workspaces and every key tab cleanly', async ({ page }) => {
    const username = process.env.E2E_USERNAME || 'admin'
    const password = process.env.E2E_PASSWORD
    test.skip(!password, 'Set E2E_PASSWORD env var to run authenticated UI flow checks')

    const pageErrors: string[] = []
    const serverErrors: string[] = []
    page.on('pageerror', (err) => pageErrors.push(err.message))
    page.on('response', (resp) => {
      if (resp.status() >= 500) serverErrors.push(`${resp.status()} ${resp.url()}`)
    })

    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto('/login')
    await page.locator('form[data-hydrated="true"]').waitFor({ state: 'attached', timeout: 15000 })
    await page.fill('#username', username)
    await page.fill('#password', password!)
    await page.getByRole('button', { name: /Establish Enterprise Connection/i }).click()
    await page.waitForURL((url) => url.pathname === '/', { timeout: 20000 })

    // 1. Live Sentry -> Live CCTV Wall (with mounted Priority Alerts sidebar)
    await expect(page.getByText('Priority Alerts')).toBeVisible({ timeout: 15000 })
    await page.waitForTimeout(1200)
    await page.screenshot({ path: path.join(SHOT_DIR, '02_live_sentry_wall.png') })

    // 2. Live Alerts & Detections
    await page.getByRole('tab', { name: /Live Alerts & Detections/i }).click()
    await expect(page.getByText(/Active Sentry Alerts/i).first()).toBeVisible({ timeout: 10000 })
    await expect(page.getByText('Loading live alerts...')).toHaveCount(0, { timeout: 10000 })
    await page.waitForTimeout(400)
    await page.screenshot({ path: path.join(SHOT_DIR, '03_alerts_and_detections.png') })

    // 3. System Health
    await page.getByRole('tab', { name: /System Health/i }).click()
    await expect(page.getByText(/Cameras & Edge Nodes/i)).toBeVisible({ timeout: 10000 })
    await page.waitForTimeout(500)
    await page.screenshot({ path: path.join(SHOT_DIR, '04_system_health.png') })

    // 4. Workforce Attendance (verify real AttendanceTab now mounts!)
    await page.locator('#ws-btn-attendance').click()
    await expect(page.getByText(/Workforce Attendance & Shifts/i)).toBeVisible({ timeout: 10000 })
    await expect(page.getByText(/Live Tripwire Sync/i)).toBeVisible()
    await page.waitForTimeout(500)
    await page.screenshot({ path: path.join(SHOT_DIR, '05_workforce_attendance.png') })

    // 5. Analytics & Insights (verify restored Analytics tab!)
    await page.getByRole('tab', { name: /Analytics & Insights/i }).click()
    await page.waitForTimeout(800)
    await page.screenshot({ path: path.join(SHOT_DIR, '06_analytics.png') })

    // 6. Asset Flow -> Asset & Bay Dwells, Hazard Shield, Visual ROI Studio, AI Layers
    await page.locator('#ws-btn-asset').click()
    await expect(page.getByText(/Asset Flow & Inventory Dwell Intelligence/i)).toBeVisible({ timeout: 10000 })
    await expect(page.getByText('Loading assets...')).toHaveCount(0, { timeout: 10000 })
    await page.waitForTimeout(400)
    await page.screenshot({ path: path.join(SHOT_DIR, '07_asset_flow.png') })

    await page.getByRole('tab', { name: /Hazard & Pest Shield/i }).click()
    await expect(page.getByText(/Environmental, Small Pest & Perimeter Hazard Shield/i)).toBeVisible({ timeout: 10000 })
    await page.waitForTimeout(600)
    await page.screenshot({ path: path.join(SHOT_DIR, '08_hazard_shield.png') })

    await page.getByRole('tab', { name: /Visual ROI Studio/i }).click()
    await expect(page.getByText(/Interactive Visual ROI Studio/i)).toBeVisible({ timeout: 10000 })
    await expect(page.getByText('Loading cameras...')).toHaveCount(0, { timeout: 10000 })
    await page.waitForTimeout(1000)
    await page.screenshot({ path: path.join(SHOT_DIR, '09_roi_studio.png') })

    await page.getByRole('tab', { name: /AI Layers & Rules/i }).click()
    await expect(page.getByText(/Execution Runtime/i)).toBeVisible({ timeout: 10000 })
    await expect(page.getByText(/PPE detector/i)).toBeVisible()
    await page.waitForTimeout(500)
    await page.screenshot({ path: path.join(SHOT_DIR, '10_ai_layers.png') })

    // 7. CCTV Audit -> Hard Disk Audit + Operational Visits Ledger
    await page.locator('#ws-btn-audit').click()
    await expect(page.getByText(/Standalone CCTV Hard Disk Audit/i)).toBeVisible({ timeout: 10000 })
    await page.waitForTimeout(500)
    await page.screenshot({ path: path.join(SHOT_DIR, '11_cctv_audit.png') })

    await page.getByRole('tab', { name: /Operational Visits Ledger/i }).click()
    await expect(page.locator('select', { hasText: 'All Incident Types' })).toBeVisible({ timeout: 10000 })
    await expect(page.getByText('Loading operational visits...')).toHaveCount(0, { timeout: 15000 })
    await page.waitForTimeout(400)
    await page.screenshot({ path: path.join(SHOT_DIR, '12_operational_visits.png') })

    expect(pageErrors).toEqual([])
    expect(serverErrors).toEqual([])
  })
})
