const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { chromium } = require(process.env.BATCH03_PLAYWRIGHT);

const base = process.env.BATCH03_UI_URL || 'http://localhost:3001';
const mode = process.argv[2] || 'smoke';
const out = __dirname;
const findings = [];
const screenshots = path.join(out, 'screenshots');
fs.mkdirSync(screenshots, { recursive: true });

function record(name, detail = {}) {
  findings.push({ name, ...detail });
  fs.writeFileSync(path.join(out, `browser-${mode}.json`), JSON.stringify(findings, null, 2) + '\n');
}

async function capture(page, name) {
  await page.screenshot({ path: path.join(screenshots, `${name}.png`), fullPage: true });
}

async function login(page, role, destination, fromHome = false) {
  const user = { officer: 'USR001', dean: 'USR002', it: 'USR003' }[role];
  const password = process.env[`BATCH03_${role.toUpperCase()}_PASSWORD`];
  assert(password, `Provide the seeded ${role} password in the environment`);
  if (!fromHome) await page.goto(base + destination);
  await page.waitForURL(url => url.pathname === '/login');
  assert.equal(new URL(page.url()).searchParams.get('returnTo'), destination);
  await page.getByLabel('User ID').fill(user);
  await page.locator('#password').fill(password);
  if (fromHome) {
    await page.getByRole('button', { name: 'Show password' }).click();
    assert.equal(await page.locator('#password').getAttribute('type'), 'text');
    await page.getByRole('button', { name: 'Hide password' }).click();
    assert.equal(await page.locator('#password').getAttribute('type'), 'password');
  }
  const response = page.waitForResponse(res => new URL(res.url()).pathname === '/api/auth/login');
  await page.getByRole('button', { name: 'Sign In', exact: true }).click();
  assert.equal((await response).status(), 200);
  await page.waitForURL(base + destination);
  record(`${role} signed in`, { destination });
}

async function smoke(browser) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  await page.goto(base);
  const workspaces = page.getByRole('navigation', { name: 'Admissions workspaces' });
  assert.equal(await workspaces.getByRole('link').count(), 5);
  await capture(page, '01-home');
  await workspaces.getByRole('link', { name: 'Processing Dashboard' }).click();
  await page.getByLabel('User ID').waitFor();
  await capture(page, '02-login');
  await login(page, 'officer', '/review-queue', true);
  assert.equal(await page.getByRole('link', { name: 'Final Decisions', exact: true }).count(), 0);
  const search = page.getByRole('searchbox', { name: 'Search applicants' }).or(page.getByLabel('Search applicants'));
  await page.getByText('APP_021', { exact: true }).waitFor();
  const ledger = page.getByRole('region', { name: 'Applicant processing ledger' });
  assert.equal(await ledger.getByRole('row').count(), 21);
  await capture(page, '03-processing-dashboard');
  await search.fill('APP_040');
  assert.equal(await ledger.getByRole('row').count(), 2);
  await page.getByText('APP_040', { exact: true }).waitFor();
  await search.fill('NO_SUCH_APPLICANT');
  await page.getByText(/no applicants match/i).first().waitFor();
  await search.fill('');
  await page.getByLabel('Filter by status').selectOption('READY_FOR_REVIEW');
  assert.ok(await ledger.getByRole('row').count() > 1);
  await page.getByRole('button', { name: 'Refresh', exact: true }).click();
  await ledger.waitFor();
  record('Processing Dashboard search, status filter, refresh and applicant count');

  await page.goto(`${base}/statistics`);
  await page.getByText(/20 of 20 applications/).waitFor();
  await capture(page, '04-statistics');
  const decisionFilter = page.locator('label').filter({ hasText: /^Final decision/ }).locator('select');
  const [result] = await Promise.all([
    page.waitForResponse(res => new URL(res.url()).pathname === '/api/statistics' && new URL(res.url()).searchParams.get('decision') === 'UNRECORDED'),
    decisionFilter.selectOption('UNRECORDED'),
  ]);
  assert.equal(result.status(), 200);
  await page.getByText(/20 of 20 applications/).waitFor();
  await page.getByRole('button', { name: 'Reset filters' }).click();
  await page.getByRole('button', { name: 'Country', exact: true }).click();
  assert.equal(await page.getByRole('button', { name: 'Country', exact: true }).getAttribute('aria-pressed'), 'true');
  await page.evaluate(() => { window.print = () => { window.__printedByTest = true; }; });
  await page.getByRole('button', { name: /Print report/ }).click();
  assert.equal(await page.evaluate(() => window.__printedByTest), true);
  await page.emulateMedia({ media: 'print' });
  await capture(page, '05-statistics-print-layout');
  await page.emulateMedia({ media: 'screen' });
  record('Statistics rendered with 20 records, decision filter, reset, geography toggle and print callback');
  await page.goto(`${base}/final-decisions`);
  await page.waitForURL(base + '/access-denied');
  await capture(page, '06-access-denied');
  await page.getByRole('button', { name: 'Sign Out' }).click();
  await page.waitForURL(base + '/');
  assert.equal((await page.request.get(`${base}/api/applicants`)).status(), 401);
  record('Officer denied Dean workspace; sign-out revoked the session');
  await page.close();
}

async function review(browser) {
  const app = process.argv[3];
  assert.match(app, /^APP_0[234]\d$/);
  const officer = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  await login(officer, 'officer', '/review-queue');
  await officer.getByRole('link', { name: `Open dossier for ${app}` }).click();
  await officer.waitForURL(url => url.pathname === '/applicant-review' && url.searchParams.get('appId') === app);
  await officer.getByRole('heading', { name: 'Q&A Assistant' }).waitFor();
  const dossierHttp = await officer.request.get(`${base}/api/dossier?appId=${app}`);
  assert.equal(dossierHttp.status(), 200);
  const dossier = await dossierHttp.json();
  fs.writeFileSync(path.join(out, `ui-dossier-${app}.json`), JSON.stringify(dossier, null, 2) + '\n');
  const links = officer.getByRole('link', { name: /View Full/i });
  await links.first().waitFor();
  const documentChecks = [];
  for (const link of await links.all()) {
    const href = new URL(await link.getAttribute('href'), base);
    const response = await officer.request.get(href.href);
    assert.equal(response.status(), 200);
    assert.match(response.headers()['content-type'], /application\/pdf/);
    assert.equal(response.headers()['cache-control'], 'private, no-store');
    const file = href.searchParams.get('file');
    const expected = fs.readFileSync(path.join(out, '../../data/batches/batch_03', app, file));
    const bytes = await response.body();
    assert.ok(expected.equals(bytes), file);
    documentChecks.push({ file, sha256: crypto.createHash('sha256').update(bytes).digest('hex') });
  }
  await capture(officer, '07-applicant-review');
  record('Saved dossier rendered and original PDF links returned byte-identical private responses', { app, documentChecks });

  const submit = officer.getByRole('button', { name: 'Submit recommendation' });
  assert.equal(await submit.isDisabled(), true);
  await officer.getByText('Recommend Waitlist', { exact: true }).click();
  assert.equal(await officer.getByRole('radio', { name: /recommend waitlist/i }).isChecked(), true);
  assert.equal(await submit.isDisabled(), true);
  await officer.getByText('I confirm I submitted a confidential recommendation', { exact: true }).click();
  await submit.click();
  await officer.getByText(/Recommendation saved and shared/i).waitFor();
  await officer.getByText('Recommend Accept', { exact: true }).click();
  await officer.getByRole('button', { name: 'Discard changes' }).click();
  assert.equal(await officer.getByRole('radio', { name: /recommend waitlist/i }).isChecked(), true);
  await officer.getByText('Recommend Accept', { exact: true }).click();
  await officer.getByText('I confirm I submitted a confidential recommendation', { exact: true }).click();
  await officer.getByRole('button', { name: 'Update recommendation' }).click();
  await officer.getByText(/Recommendation saved and shared/i).waitFor();
  await capture(officer, '08-recommendation-saved');
  const queue = await (await officer.request.get(`${base}/api/applicants/review-queue`)).json();
  const entry = queue.applicants.find(row => row.appId === app);
  assert.equal(entry.reviewerRecommendation, 'ACCEPT');
  assert.equal(entry.finalDecision, null);
  record('Officer confirmation, submission, discard and revision persisted without setting a final decision', { app });

  const dean = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  await login(dean, 'dean', '/final-decisions');
  await dean.getByLabel('Search applicants').fill(app);
  const view = dean.getByRole('button', { name: `View decision form for ${app}` });
  await view.click();
  const form = dean.getByRole('region', { name: /Record Dean/ });
  await form.getByText(/Recommend Accept/i).waitFor();
  await capture(dean, '09-dean-decision-form');
  const submitDecision = dean.getByRole('button', { name: 'Submit Final Decision' });
  await dean.getByRole('radio', { name: 'Waitlist' }).check();
  assert.equal(await submitDecision.isDisabled(), true);
  await dean.getByRole('checkbox', { name: /confirm this is the Dean/i }).check();
  await submitDecision.click();
  await dean.getByText(/decision recorded for/i).waitFor();
  await capture(dean, '10-decision-recorded');
  await verifyRecordedDecision(officer, dean, app);
  await groundedChat(officer, app);
  await officer.close();
  await dean.close();
}

async function verifyRecordedDecision(officer, dean, app) {
  const decisions = await (await dean.request.get(`${base}/api/applicants/final-decision-queue`)).json();
  assert.equal(decisions.totals.recorded, 1);
  assert.ok(!decisions.applicants.some(row => row.appId === app));
  await officer.goto(`${base}/applicant-review?appId=${app}`);
  await officer.getByText(/recommendation is locked/i).waitFor();
  assert.equal(await officer.getByRole('radio', { name: /recommend waitlist/i }).isDisabled(), true);
  const recommendation = await officer.request.get(`${base}/api/applicants/${app}/recommendation`);
  const locked = await recommendation.json();
  assert.equal(locked.finalDecision, 'WAITLIST');
  assert.equal(locked.recommendation, 'ACCEPT');
  const duplicate = await dean.request.put(`${base}/api/applicants/${app}/final-decision`, { data: { final_decision: 'ACCEPT' }, headers: { Origin: base } });
  assert.equal(duplicate.status(), 409);
  const lockedWrite = await officer.request.put(`${base}/api/applicants/${app}/recommendation`, { data: { recommendation: 'DECLINE' }, headers: { Origin: base } });
  assert.equal(lockedWrite.status(), 409);
  await capture(officer, '11-final-decision-lock');
  record('Decision recorded and removed from the pending queue; duplicate decision and recommendation changes refused', { app, totals: decisions.totals, locked });
}

async function verify(browser) {
  const app = process.argv[3];
  assert.match(app, /^APP_0[234]\d$/);
  const officer = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  const dean = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  await login(officer, 'officer', '/review-queue');
  await login(dean, 'dean', '/final-decisions');
  await capture(dean, '10-decision-queue-after-save');
  await verifyRecordedDecision(officer, dean, app);
  await groundedChat(officer, app);
  await officer.close();
  await dean.close();
}

async function groundedChat(officer, app) {
  const conversation = officer.getByRole('log', { name: 'Applicant Q&A conversation' });
  const question = 'What is the unweighted GPA? Cite the source document and page, and say if the dossier does not establish it.';
  await officer.getByRole('textbox', { name: 'Question about this applicant' }).fill(question);
  const chat = officer.waitForResponse(res => new URL(res.url()).pathname === '/api/chat', { timeout: 900_000 });
  await officer.getByRole('textbox', { name: 'Question about this applicant' }).press('Enter');
  const result = await chat;
  const answer = await result.json();
  await conversation.getByText(answer.reply ? /GPA/i : /error|Ollama/i).last().waitFor().catch(() => {});
  await capture(officer, '12-grounded-chat');
  record('Browser Q&A response', { app, question, status: result.status(), answer });
  assert.equal(result.status(), 200);
  assert.ok(answer.reply, 'Model returned an empty answer');
}

async function navigation(browser) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  await login(page, 'officer', '/applicant-review?appId=APP_021');
  await page.getByRole('heading', { name: 'Original Documents' }).waitFor();
  const applicant = page.getByRole('region', { name: 'Selected applicant' }).locator('select');
  assert.deepEqual(await applicant.locator('option').evaluateAll(options => options.map(o => o.value).filter(id => ['APP_021', 'APP_022', 'APP_023'].includes(id))), ['APP_021', 'APP_023']);
  await applicant.selectOption('APP_023');
  await page.waitForURL(url => url.searchParams.get('appId') === 'APP_023');
  const newDocuments = page.getByRole('link', { name: /View Full/i });
  await newDocuments.first().waitFor();
  assert.ok((await newDocuments.evaluateAll(links => links.map(link => link.href))).every(href => new URL(href).searchParams.get('appId') === 'APP_023'));
  await capture(page, '17-second-applicant');
  await page.goto(`${base}/applicant-review?appId=APP_022`);
  await page.getByText('Could not load APP_022', { exact: true }).waitFor();
  assert.equal(await page.getByRole('heading', { name: 'Original Documents' }).count(), 0);
  await capture(page, '18-failed-dossier-state');
  await page.getByRole('button', { name: /Back to Previous Screen/i }).click();
  await page.waitForURL(`${base}/review-queue`);
  record('Applicant selector switches to the correct dossier and documents, preserves the URL, and omits the failed run');
  record('Direct failed-dossier link displays an error and Back returns to the dashboard');
  await page.close();
}

async function itQueue(browser) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  await login(page, 'it', '/error-queue');
  await page.getByLabel('Filter by category').waitFor();
  const response = await page.request.get(`${base}/api/exceptions`);
  assert.equal(response.status(), 200);
  const payload = await response.json();
  const agent = mode === 'it-agent';
  fs.writeFileSync(path.join(out, agent ? 'ui-it-agent-exceptions.json' : 'ui-it-exceptions.json'), JSON.stringify(payload, null, 2) + '\n');
  if (agent) {
    const failure = payload.exceptions.find(row => row.applicantId === 'APP_022');
    assert.equal(failure.category, 'AI Validation Failure');
    assert.equal(failure.hasDossier, false);
    record('Actual model validation failure visible to IT without a published dossier', { appId: failure.applicantId, status: failure.status, severity: failure.severity });
  }
  if (process.env.BATCH03_NEGATIVE_DATABASE === '1') {
    assert.deepEqual(payload.exceptions.map(item => item.applicantId).sort(), ['APP_026', 'APP_098']);
    await page.getByRole('button', { name: 'View Details' }).first().waitFor();
    await page.getByLabel('Filter by priority').selectOption('MEDIUM');
    assert.equal(await page.getByRole('button', { name: 'View Details' }).count(), 1);
    await page.getByLabel('Filter by category').selectOption('Orphan Document');
    assert.equal(await page.getByRole('button', { name: 'View Details' }).count(), 1);
    await page.getByRole('button', { name: 'Refresh queue' }).click();
    await page.getByRole('button', { name: 'View Details' }).waitFor();
    record('Only damaged and orphan documents appeared in IT; priority, category and refresh worked', { count: payload.exceptions.length });
  }
  await capture(page, agent ? '15-it-agent-failure-queue' : '13-it-error-queue');
  const details = page.getByRole('button', { name: 'View Details' });
  if (await details.count()) {
    await details.first().click();
    await page.waitForURL(url => /^\/error-queue\/.+/.test(url.pathname));
    await capture(page, agent ? '16-it-agent-failure-details' : '14-it-incident-detail');
    record('IT user loaded the exception list and opened a technical incident');
  } else {
    record('IT user loaded exception queue; no incident details were available');
  }
  await page.goto(`${base}/applicant-review`);
  await page.waitForURL(base + '/access-denied');
  record('IT user denied dossier workspace');
  await page.close();
}

async function finalViews(browser) {
  const state = JSON.parse(fs.readFileSync(path.join(out, 'final-reconciliation.json'), 'utf8'));
  const browserCounts = {};
  for (const role of ['officer', 'dean', 'it']) {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
    if (role === 'officer') {
      await login(page, role, '/review-queue');
      await page.getByRole('region', { name: 'Applicant processing ledger' }).waitFor();
      const response = await page.request.get(`${base}/api/applicants/review-queue`);
      assert.equal(response.status(), 200);
      const { applicants } = await response.json();
      assert.equal(applicants.length, 20);
      for (const row of applicants) browserCounts[row.applicationStatus] = (browserCounts[row.applicationStatus] || 0) + 1;
      assert.deepEqual(browserCounts, state.db_applicant_statuses);
      await capture(page, '19-final-processing-dashboard');
    } else if (role === 'dean') {
      await login(page, role, '/final-decisions');
      const response = await page.request.get(`${base}/api/applicants/final-decision-queue`);
      assert.equal(response.status(), 200);
      const { totals } = await response.json();
      assert.deepEqual(totals, { awaiting: state.persisted_dossiers - 2, recorded: 2, total: 20 });
      await page.getByRole('region', { name: 'Applicants awaiting a final decision' }).waitFor();
      await capture(page, '20-final-dean-queue');
      record('Dean stored decision and pending counts', { totals });
    } else {
      await login(page, role, '/error-queue');
      const response = await page.request.get(`${base}/api/exceptions`);
      assert.equal(response.status(), 200);
      const { exceptions } = await response.json();
      assert.equal(exceptions.filter(row => row.status === 'AI_VALIDATION_FAILED').length, state.db_applicant_statuses.AI_VALIDATION_FAILED);
      await page.getByRole('button', { name: 'View Details' }).first().waitFor();
      await capture(page, '21-final-it-queue');
      record('IT saw the final model-validation failures', { total: exceptions.length, appIds: exceptions.map(row => row.applicantId) });
    }
    await page.close();
  }
  record('Processing Dashboard matches the final PostgreSQL status counts', { browserCounts });
}

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.BATCH03_CHROME, headless: true });
  try {
    const action = { smoke, review, verify, navigation, it: itQueue, 'it-agent': itQueue, final: finalViews }[mode];
    assert(action, 'Expected smoke, review, verify, navigation, it, it-agent or final');
    await action(browser);
    record('Browser scenario completed');
  } catch (error) {
    record('Browser scenario failed', { error: String(error) });
    throw error;
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
