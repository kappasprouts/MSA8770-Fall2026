const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const base = 'http://localhost:3001';
const out = __dirname;

async function main() {
  const login = await fetch(`${base}/api/auth/login`, {
    method: 'POST', headers: { Origin: base, 'Content-Type': 'application/json' },
    body: JSON.stringify({ userId: 'USR001', password: process.env.BATCH03_OFFICER_PASSWORD }),
  });
  assert.equal(login.status, 200);
  const headers = { cookie: login.headers.get('set-cookie').split(';')[0] };
  const cases = [];
  async function check(query, expected) {
    const response = await fetch(`${base}/api/statistics${query}`, { headers });
    const row = { query, status: response.status, expected, body: await response.json() };
    cases.push(row);
    fs.writeFileSync(path.join(out, 'statistics-live-api.json'), JSON.stringify(cases, null, 2) + '\n');
    assert.equal(response.status, expected);
    return row.body;
  }

  const totals = await check('', 200);
  assert.equal(totals.total, 20);
  assert.equal(totals.recorded, 1);
  assert.ok(!JSON.stringify(totals).includes('APP_021'));
  assert.equal((await check('?decision=WAITLIST', 200)).total, 1);
  assert.equal((await check('?decision=UNRECORDED', 200)).total, 19);
  const approvedPeriod = totals.options.years[0].value;
  const term = totals.options.terms[0].value;
  const program = totals.options.majors[0].value;
  assert.ok((await check(`?year=${approvedPeriod}&term=${term}&major=${encodeURIComponent(program)}`, 200)).total > 0);
  assert.equal((await check('?year=1999', 200)).total, 0);
  await check('?decision=INVALID', 400);
  await fetch(`${base}/api/auth/logout`, { method: 'POST', headers: { ...headers, Origin: base } });
}

main().catch(error => { console.error(error); process.exitCode = 1; });
