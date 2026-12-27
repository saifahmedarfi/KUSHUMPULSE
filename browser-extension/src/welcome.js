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

// step 1: the desktop app (checked every few seconds until it answers)
document.getElementById('cmd').textContent = KUSHUM_INSTALL;
document.getElementById('copy').addEventListener('click', e => copyInstall(e.target));
watchDesktop(h => {
    document.getElementById('d-checking').hidden = true;
    document.getElementById('d-missing').hidden = !!h;
    const ok = document.getElementById('d-ok');
    ok.hidden = !h;
    if (h)
        api.runtime.sendMessage({type: 'desktop'}).catch(() => {});
    if (h)
        ok.textContent = `✓ Connected to KushumPulse ${h.version || ''} on this computer. Chats and ideas now go straight to it.`;
});
