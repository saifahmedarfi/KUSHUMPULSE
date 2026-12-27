const api = globalThis.browser ?? globalThis.chrome;
const key = decodeURIComponent(location.hash.slice(1));
const store = api.storage.session ?? api.storage.local;
const $ = id => document.getElementById(id);

async function load() {
    if (!/^pending-\d+$/.test(key))
        return null;
    const v = await store.get(key);
    return v[key] || null;
}

(async () => {
    const data = await load();
    if (!data) {
        $('summary').textContent = 'This capture has expired. Go back to the conversation and capture it again.';
        $('retry').disabled = true;
        return;
    }
    $('summary').textContent = `“${data.title || 'Conversation'}”: ${data.messages.length} messages from ${data.platform}.`;
    $('retry').addEventListener('click', async () => {
        $('status').textContent = 'Trying…';
        const r = await api.runtime.sendMessage({type: 'retry', data});
        if (r && r.ok) {
            await store.remove(key);
            location.href = r.url;
        } else {
            $('status').textContent = `Still not reachable (${(r && r.error) || 'no answer'}).`;
        }
    });
    $('discard').addEventListener('click', async () => {
        await store.remove(key);
        window.close();
    });
})();
