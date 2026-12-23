import { t } from './i18n';

const BASE = import.meta.env.BASE_URL.replace(/\/$/, '');

let onUnauthorized = () => {};
export function setUnauthorizedHandler(fn) {
    onUnauthorized = fn;
}

export async function api(path, { method = 'GET', body } = {}) {
    let resp;
    try {
        resp = await fetch(`${BASE}/api${path}`, {
            method,
            headers: { 'x-steamrecorder': '1', ...(body ? { 'content-type': 'application/json' } : {}) },
            body: body ? JSON.stringify(body) : undefined
        });
    } catch {
        throw new Error(t('连不上 SteamRecorder 服务'));
    }
    const data = await resp.json().catch(() => null);
    if (resp.status === 401) onUnauthorized();
    if (!resp.ok) throw new Error(typeof data?.detail === 'string' ? t(data.detail) : t('请求失败（{n}）', { n: resp.status }));
    return data;
}
