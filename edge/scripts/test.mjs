import assert from 'node:assert/strict';
import worker from '../src/worker.js';

const env = {
  ORIGIN_URL: 'https://home-sweet-home-phn35xlhfa-uc.a.run.app',
  ORIGIN_SECRET: 'super-secret-value',
};

// 1. Misconfigured worker fails closed with 500
{
  const res = await worker.fetch(new Request('https://coyoacan.urdaibayc.com/'), {
    ORIGIN_URL: env.ORIGIN_URL,
  });
  assert.equal(res.status, 500);
}

// 2. HTTP traffic with cf-visitor upgrades to HTTPS
{
  const res = await worker.fetch(
    new Request('http://coyoacan.urdaibayc.com/terminal?x=1', {
      headers: { 'cf-visitor': '{"scheme":"http"}' },
    }),
    env
  );
  assert.equal(res.status, 301);
  assert.equal(res.headers.get('location'), 'https://coyoacan.urdaibayc.com/terminal?x=1');
}

// 3. Proxies to Cloud Run with X-Origin-Secret and X-Forwarded-Host, rewrites origin Location
{
  let capturedUrl;
  let capturedInit;
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    capturedUrl = url;
    capturedInit = init;
    return new Response('ok', {
      status: 302,
      headers: {
        location: `${env.ORIGIN_URL}/portal`,
      },
    });
  };

  try {
    const res = await worker.fetch(
      new Request('https://migracion.urdaibayc.com/api/tasks?a=1', {
        method: 'GET',
        headers: { host: 'migracion.urdaibayc.com' },
      }),
      env
    );

    assert.equal(capturedUrl, `${env.ORIGIN_URL}/api/tasks?a=1`);
    assert.equal(capturedInit.headers.get('x-origin-secret'), env.ORIGIN_SECRET);
    assert.equal(capturedInit.headers.get('x-forwarded-host'), 'migracion.urdaibayc.com');
    assert.equal(capturedInit.headers.has('host'), false);
    assert.equal(res.status, 302);
    assert.equal(res.headers.get('location'), 'https://migracion.urdaibayc.com/portal');
  } finally {
    globalThis.fetch = originalFetch;
  }
}

console.log('All edge Worker tests passed.');
