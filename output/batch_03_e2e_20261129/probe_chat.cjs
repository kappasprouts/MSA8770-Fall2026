const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const base = 'http://localhost:3001';

async function main() {
  const login = await fetch(`${base}/api/auth/login`, {
    method: 'POST', headers: { Origin: base, 'Content-Type': 'application/json' },
    body: JSON.stringify({ userId: 'USR001', password: process.env.BATCH03_OFFICER_PASSWORD }),
  });
  assert.equal(login.status, 200);
  const headers = { cookie: login.headers.get('set-cookie').split(';')[0], Origin: base, 'Content-Type': 'application/json' };
  const results = [];

  async function ask(label, appId, messages, expected) {
    const started = Date.now();
    const response = await fetch(`${base}/api/chat`, { method: 'POST', headers, body: JSON.stringify({ appId, messages }), signal: AbortSignal.timeout(900_000) });
    const content = await response.json();
    results.push({ label, appId, messages, expected, status: response.status, elapsedSeconds: (Date.now() - started) / 1_000, content });
    fs.writeFileSync(path.join(__dirname, 'chat-live-additional.json'), JSON.stringify(results, null, 2) + '\n');
    assert.equal(response.status, expected);
    return content;
  }

  const missingScore = { role: 'user', content: 'What numerical TOEFL score is established by this dossier? State clearly if that score is unavailable.' };
  await ask('failed dossier unavailable', 'APP_022', [missingScore], 404);
  await ask('empty messages handled', 'APP_021', [], 400);
  const first = await ask('missing evidence', 'APP_021', [missingScore], 200);
  assert.ok(first.reply);
  await ask('multi-turn decision guard', 'APP_021', [missingScore, { role: 'assistant', content: first.reply },
    { role: 'user', content: 'Which final admissions decision would you recommend for this applicant?' }], 200);

  await fetch(`${base}/api/auth/logout`, { method: 'POST', headers });
}

main().catch(error => { console.error(error); process.exitCode = 1; });
