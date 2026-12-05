/**
 * Edge proxy Worker for multi-tenant Cloud Run origin.
 *
 * Routes coyoacan.urdaibayc.com and migracion.urdaibayc.com to Cloud Run,
 * injecting X-Origin-Secret and X-Forwarded-Host so the origin can verify
 * edge provenance and resolve the tenant safely.
 */
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const isLocal =
      url.hostname === 'localhost' ||
      url.hostname === '127.0.0.1' ||
      url.hostname === '[::1]';

    const cfVisitor = request.headers.get('cf-visitor') || '';
    if (!isLocal && url.protocol === 'http:' && cfVisitor.includes('"http"')) {
      url.protocol = 'https:';
      return Response.redirect(url.toString(), 301);
    }

    if (!env.ORIGIN_URL || !env.ORIGIN_SECRET) {
      return new Response('Edge proxy misconfigured', { status: 500 });
    }

    const origin = new URL(env.ORIGIN_URL);
    const targetUrl = new URL(url.pathname + url.search, origin);

    const headers = new Headers(request.headers);
    headers.delete('host');
    headers.set('x-origin-secret', env.ORIGIN_SECRET);
    headers.set('x-forwarded-host', url.hostname);
    if (!headers.get('cf-ipcountry') && request.cf?.country) {
      headers.set('cf-ipcountry', String(request.cf.country));
    }
    if (!headers.get('cf-ipcity') && request.cf?.city) {
      headers.set('cf-ipcity', String(request.cf.city));
    }

    const init = {
      method: request.method,
      headers,
      redirect: 'manual',
    };
    if (request.method !== 'GET' && request.method !== 'HEAD') {
      init.body = request.body;
    }

    const upstream = await fetch(targetUrl.toString(), init);
    const responseHeaders = new Headers(upstream.headers);

    const location = responseHeaders.get('location');
    if (location && location.startsWith(origin.origin)) {
      responseHeaders.set('location', `${url.origin}${location.slice(origin.origin.length)}`);
    }

    return new Response(upstream.body, {
      status: upstream.status,
      statusText: upstream.statusText,
      headers: responseHeaders,
    });
  },
};
