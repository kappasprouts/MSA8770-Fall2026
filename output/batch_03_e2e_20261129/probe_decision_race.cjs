const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const base = 'http://localhost:3001';
const app = 'APP_023';

async function main() {
  const session = await fetch(`${base}/api/auth/login`, {
    method: 'POST', headers: { Origin: base, 'Content-Type': 'application/json' },
    body: JSON.stringify({ userId: 'USR002', password: process.env.BATCH03_DEAN_PASSWORD }),
  });
  assert.equal(session.status, 200);
  const headers = { cookie: session.headers.get('set-cookie').split(';')[0], Origin: base, 'Content-Type': 'application/json' };
  const before = await (await fetch(`${base}/api/applicants/final-decision-queue`, { headers })).json();
  assert.ok(before.applicants.some(row => row.appId === app));
  const results = await Promise.all(['ACCEPT', 'DECLINE'].map(async decision => {
    const response = await fetch(`${base}/api/applicants/${app}/final-decision`, {
      method: 'PUT', headers, body: JSON.stringify({ final_decision: decision }),
    });
    return { submitted: decision, status: response.status, response: await response.json() };
  }));
  const after = await (await fetch(`${base}/api/applicants/final-decision-queue`, { headers })).json();
  fs.writeFileSync(path.join(__dirname, 'decision-concurrency.json'), JSON.stringify({
    app, results, counts_before: before.totals, counts_after: after.totals,
    remains_pending: after.applicants.some(row => row.appId === app),
  }, null, 2) + '\n');
  assert.deepEqual(results.map(row => row.status).sort(), [200, 409]);
  assert.equal(after.totals.recorded, before.totals.recorded + 1);
  assert.ok(!after.applicants.some(row => row.appId === app));
  await fetch(`${base}/api/auth/logout`, { method: 'POST', headers });
}

main().catch(error => { console.error(error); process.exitCode = 1; });
