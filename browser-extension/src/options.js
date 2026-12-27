const api = globalThis.browser ?? globalThis.chrome;
const $ = id => document.getElementById(id);

(async () => {
    const v = await api.storage.local.get('port');
    $('port').value = v.port || 47321;
})();

$('save').addEventListener('click', async () => {
    const p = Number($('port').value);
    if (!Number.isInteger(p) || p < 1025 || p > 65535) {
        $('status').textContent = 'Port must be between 1025 and 65535.';
        return;
    }
    await api.storage.local.set({port: p});
    $('status').textContent = 'Saved.';
});

$('test').addEventListener('click', async () => {
    const p = Number($('port').value) || 47321;
    try {
        const r = await fetch(`http://127.0.0.1:${p}/api/health`, {credentials: 'omit', cache: 'no-store'});
        const j = await r.json();
        $('status').textContent = j.ok ? `Connected to KushumPulse ${j.version} 🐾` : 'Unexpected answer.';
    } catch (e) {
        $('status').textContent = `Not reachable: is KushumPulse running? (${e.message})`;
    }
});
