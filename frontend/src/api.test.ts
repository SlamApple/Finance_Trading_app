import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, api, buildQuery, canAct, clearToken, getToken, setToken } from './api';
import { eur, num, pct, pnlClass, ts } from './format';

describe('format', () => {
  it('formats money, numbers and percentages for display', () => {
    expect(eur('2000.00000000')).toMatch(/2\.000,00\s€/);
    expect(eur(null)).toBe('–');
    expect(eur('abc')).toBe('–');
    expect(num('1.5')).toBe('1,50');
    expect(pct(0.4567)).toBe('0.46 %');
    expect(pct('')).toBe('–');
  });

  it('shows timestamps with date, time and offset', () => {
    expect(ts('2026-03-03T09:40:00+01:00')).toBe('2026-03-03 09:40:00 (+01:00)');
    expect(ts('2026-03-03T09:40:00.123456+00:00')).toBe('2026-03-03 09:40:00 (+00:00)');
    expect(ts(null)).toBe('–');
    expect(ts('garbage')).toBe('garbage');
  });

  it('classifies profit and loss', () => {
    expect(pnlClass('5')).toBe('positive');
    expect(pnlClass('-5')).toBe('negative');
    expect(pnlClass('0')).toBe('');
    expect(pnlClass(null)).toBe('');
  });
});

describe('api client', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    clearToken();
  });

  it('builds queries without empty values', () => {
    expect(buildQuery({ a: 'x', b: '', c: undefined, d: 3 })).toBe('?a=x&d=3');
    expect(buildQuery()).toBe('');
  });

  it('keeps the token in sessionStorage and sends it as a bearer header', async () => {
    setToken('secret-token');
    expect(getToken()).toBe('secret-token');
    const fetchMock = vi.fn().mockResolvedValue(new Response('{"ok":true}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    await api.get('/api/status', { x: 1 });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/status?x=1');
    expect(init.headers.Authorization).toBe('Bearer secret-token');
    expect(JSON.stringify(init)).not.toContain('secret-token'.toUpperCase());
  });

  it('turns error responses into ApiError with the server message', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{"error":"ACTIVE mode is locked","reasons":["a"]}', { status: 409 })));
    await expect(api.post('/api/mode', { mode: 'ACTIVE' })).rejects.toMatchObject({ status: 409, message: 'ACTIVE mode is locked' });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('<html>', { status: 502 })));
    const err = (await api.get('/x').catch((e: unknown) => e)) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(502);
  });

  it('checks roles by rank', () => {
    expect(canAct('admin', 'operator')).toBe(true);
    expect(canAct('viewer', 'operator')).toBe(false);
    expect(canAct(null, 'viewer')).toBe(false);
  });
});
