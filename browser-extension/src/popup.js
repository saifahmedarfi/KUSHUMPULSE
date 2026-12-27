const api = globalThis.browser ?? globalThis.chrome;
const $ = id => document.getElementById(id);
const AI_ORIGINS = ['*://chatgpt.com/*', '*://chat.openai.com/*', '*://claude.ai/*', '*://gemini.google.com/*'];
let tab = null;

async function port() {
    const v = await api.storage.local.get('port');
    return Number(v.port) || 47321;
}

async function post(path, data) {
    const r = await fetch(`http://127.0.0.1:${await port()}${path}`, {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data),
        credentials: 'omit', cache: 'no-store'});
    const j = await r.json().catch(() => ({}));
    if (!r.ok)
        throw new Error(j.error || `HTTP ${r.status}`);
    return j;
}

function setStatus(el, text, cls) {
    el.textContent = text;
    el.className = `status ${cls || ''}`;
}

async function health() {
    try {
        const r = await fetch(`http://127.0.0.1:${await port()}/api/health`, {cache: 'no-store', credentials: 'omit'});
        const j = await r.json();
        $('health').textContent = j.ok ? 'running on this computer 🐾' : 'unexpected answer';
        $('health').className = 'small ok';
        return true;
    } catch {
        $('health').textContent = 'desktop app not connected';
        $('health').className = 'small warn';
        $('install').hidden = false;
        // keep looking: the popup turns green as soon as the desktop app answers
        const stop = watchDesktop(h => {
            if (!h)
                return;
            stop();
            api.runtime.sendMessage({type: 'desktop'}).catch(() => {});
            $('install').hidden = true;
            $('health').textContent = 'running on this computer 🐾';
            $('health').className = 'small ok';
            chatStatus();
        });
        return false;
    }
}

async function chatStatus() {
    if (!tab || !/^https:\/\/(chatgpt\.com|chat\.openai\.com|claude\.ai|gemini\.google\.com)\//.test(tab.url || '')) {
        // any other page: explicit capture still possible
        $('chat').hidden = false;
        $('chat-label').textContent = 'This page';
        setStatus($('chat-status'), 'Capture the page to turn it into a project.', 'muted');
        return;
    }
    $('chat').hidden = false;
    let s;
    try {
        s = await post('/api/chat-status', {url: tab.url});
    } catch {
        setStatus($('chat-status'), 'KushumPulse is not reachable.', 'warn');
        return;
    }
    if (!s.conversation) {
        setStatus($('chat-status'), 'Open a conversation to sync it.', 'muted');
    } else if (!s.known) {
        setStatus($('chat-status'), 'Not synced yet. It syncs a few seconds after the page settles.', 'muted');
    } else if (s.project) {
        setStatus($('chat-status'), `✓ Linked to project “${s.project.name}”. Working here counts as progress.`, 'ok');
    } else if (s.status === 'ignored') {
        setStatus($('chat-status'), 'Marked “not a project”.', 'muted');
        $('make').hidden = false;
    } else {
        setStatus($('chat-status'), s.looks_like_project
            ? `“${s.title}” looks like a project (${s.message_count} messages synced).`
            : `Synced: “${s.title}” (${s.message_count} messages).`, '');
        $('make').hidden = false;
    }
}

async function permissions() {
    try {
        const ok = await api.permissions.contains({origins: AI_ORIGINS});
        $('perm').hidden = ok;
    } catch {
        $('perm').hidden = true;
    }
}

(async () => {
    const now = new Date();
    $('today').textContent = `${now.toLocaleDateString(undefined, {weekday: 'short'})} ${now.getDate()}`;
    [tab] = await api.tabs.query({active: true, currentWindow: true});
    const v = await api.storage.local.get('autoSync');
    $('autosync').checked = v.autoSync !== false;
    await permissions();
    if (await health())
        await chatStatus();
    $('idea').focus();
})();

$('autosync').addEventListener('change', e => api.storage.local.set({autoSync: e.target.checked}));
$('options').addEventListener('click', e => {
    e.preventDefault();
    api.runtime.openOptionsPage();
});
$('grant').addEventListener('click', async () => {
    try {
        await api.permissions.request({origins: AI_ORIGINS});
    } catch {
        // denied
    }
    await permissions();
});
$('capture').addEventListener('click', async () => {
    const r = await api.runtime.sendMessage({type: 'capture', tabId: tab.id});
    if (r && r.ok)
        window.close();
    else
        setStatus($('chat-status'), (r && r.error) || 'Capture failed.', 'warn');
});
$('make').addEventListener('click', async () => {
    $('make').disabled = true;
    try {
        const r = await post('/api/chat-to-project', {url: tab.url});
        if (r.ok === false)
            throw new Error(r.error);
        setStatus($('chat-status'), '✓ Project created. KushumPulse will keep it alive.', 'ok');
        $('make').hidden = true;
    } catch (e) {
        setStatus($('chat-status'), e.message, 'warn');
        $('make').disabled = false;
    }
});

async function saveIdea() {
    const text = $('idea').value.trim();
    if (!text)
        return;
    $('save-idea').disabled = true;
    try {
        await post('/api/idea', {text});
        $('idea').value = '';
        $('idea-status').textContent = 'Saved 🐾';
        $('idea-status').className = 'small ok';
    } catch (e) {
        $('idea-status').textContent = `Not saved: ${e.message}`;
        $('idea-status').className = 'small warn';
    }
    $('save-idea').disabled = false;
}
$('save-idea').addEventListener('click', saveIdea);
$('idea').addEventListener('keydown', e => {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
        e.preventDefault();
        saveIdea();
    }
});

$('install-cmd').textContent = KUSHUM_INSTALL;
$('install-copy').addEventListener('click', e => copyInstall(e.target));
$('install-guide').addEventListener('click', () => {
    api.tabs.create({url: api.runtime.getURL('welcome.html')});
    window.close();
});
