const api = globalThis.browser ?? globalThis.chrome;
const AI_ORIGINS = ['*://chatgpt.com/*', '*://chat.openai.com/*', '*://claude.ai/*', '*://gemini.google.com/*'];

async function refresh() {
    let ok = false;
    try {
        ok = await api.permissions.contains({origins: AI_ORIGINS});
    } catch {
        ok = true;
    }
    document.getElementById('perm').hidden = ok;
    document.getElementById('ok').hidden = !ok;
}

document.getElementById('grant').addEventListener('click', async () => {
    try {
        await api.permissions.request({origins: AI_ORIGINS});
    } catch {
        // denied
    }
    refresh();
});
refresh();
