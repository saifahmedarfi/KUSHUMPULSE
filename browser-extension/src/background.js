/* KushumPulse for Firefox: background script.
 *
 * What it does
 *  - Auto-sync: autosync.js (on chatgpt.com, claude.ai, gemini.google.com only)
 *    sends the conversation you are looking at to KushumPulse on this computer,
 *    so KushumPulse knows your chats, links them to projects and reminds you.
 *  - Toolbar popup: quick idea box, status of the current chat, capture.
 *  - Right-click on selected text: "Add to KushumPulse as an idea".
 *
 * Privacy: everything goes to http://127.0.0.1 (KushumPulse on this machine) and
 * nowhere else. No cookies, passwords, accounts or other websites are read.
 * Auto-sync can be switched off in the popup.
 */
const api = globalThis.browser ?? globalThis.chrome;
const DEFAULT_PORT = 47321;
const MENU_CAPTURE = 'kushum-capture';
const MENU_IDEA = 'kushum-idea';

async function getPort() {
    try {
        const v = await api.storage.local.get('port');
        const p = Number(v.port);
        return Number.isInteger(p) && p > 1024 && p < 65536 ? p : DEFAULT_PORT;
    } catch {
        return DEFAULT_PORT;
    }
}

async function post(path, data, timeoutMs = 8000) {
    const port = await getPort();
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), timeoutMs);
    try {
        const r = await fetch(`http://127.0.0.1:${port}${path}`, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(data),
            signal: ctl.signal,
            credentials: 'omit',
            cache: 'no-store',
        });
        const j = await r.json().catch(() => ({}));
        if (!r.ok)
            throw new Error(j.error || `HTTP ${r.status}`);
        return j;
    } finally {
        clearTimeout(timer);
    }
}

async function badge(tabId, text, color, clearAfterMs = 4000) {
    try {
        await api.action.setBadgeBackgroundColor({tabId, color: color || '#8a5cf6'});
        await api.action.setBadgeText({tabId, text});
        if (text && clearAfterMs)
            setTimeout(() => api.action.setBadgeText({tabId, text: ''}).catch(() => {}), clearAfterMs);
    } catch {
        // tab closed
    }
}

// Explicit capture with the editable preview page.
async function capture(tab) {
    if (!tab || tab.id === undefined)
        return {ok: false, error: 'no tab'};
    if (!/^https?:/.test(tab.url || 'https:')) {
        await badge(tab.id, '!', '#e01b24');
        return {ok: false, error: 'This page cannot be captured.'};
    }
    await badge(tab.id, '…', null, 0);
    let data;
    try {
        const res = await api.scripting.executeScript({target: {tabId: tab.id}, files: ['extract.js']});
        data = res && res[0] && res[0].result;
    } catch (e) {
        await badge(tab.id, '!', '#e01b24');
        return {ok: false, error: `Cannot read this page (${e.message || e})`};
    }
    if (!data || data.kushum !== 1) {
        await badge(tab.id, '!', '#e01b24');
        return {ok: false, error: 'Nothing found on this page.'};
    }
    try {
        const j = await post('/api/stage', data);
        await badge(tab.id, '✓', '#2ec27e');
        await api.tabs.create({url: j.url, index: tab.index + 1, openerTabId: tab.id});
        return {ok: true};
    } catch (e) {
        const key = `pending-${Date.now()}`;
        try {
            await (api.storage.session ?? api.storage.local).set({[key]: data});
        } catch {
            // storage unavailable
        }
        await badge(tab.id, '!', '#e5a50a');
        await api.tabs.create({url: api.runtime.getURL(`offline.html#${key}`), index: tab.index + 1});
        return {ok: false, error: 'KushumPulse is not running.'};
    }
}

async function saveIdea(text, url, tabId) {
    const j = await post('/api/idea', {text, url});
    if (tabId !== undefined)
        await badge(tabId, '✓', '#2ec27e');
    return j;
}

// Auto-sync from autosync.js
async function sync(data, tab) {
    try {
        const j = await post('/api/sync', data, 15000);
        if (tab && j && j.ok) {
            if (j.status === 'linked')
                await badge(tab.id, '✓', '#2ec27e', 0);
            else if (j.looks_like_project && j.status === 'inbox')
                await badge(tab.id, '+', '#8a5cf6', 0);
            else
                await badge(tab.id, '', null, 0);
        }
        return j;
    } catch (e) {
        return {ok: false, error: String(e.message || e)};
    }
}

function setupMenus() {
    api.contextMenus.removeAll(() => {
        api.contextMenus.create({id: MENU_IDEA, title: 'Add to KushumPulse as an idea', contexts: ['selection']});
        api.contextMenus.create({id: MENU_CAPTURE, title: 'Capture this conversation to KushumPulse', contexts: ['page']});
    });
}

// Toolbar hint while the desktop app is missing: a "!" on the cat button
async function desktopBadge() {
    let ok = false;
    try {
        const r = await fetch(`http://127.0.0.1:${await getPort()}/api/health`, {cache: 'no-store', credentials: 'omit'});
        ok = !!(await r.json()).ok;
    } catch {
        ok = false;
    }
    try {
        await api.action.setBadgeBackgroundColor({color: '#e5a50a'});
        await api.action.setBadgeText({text: ok ? '' : '!'});
        await api.action.setTitle({title: ok ? 'KushumPulse: ideas & chat sync'
            : 'KushumPulse: the desktop app is not running. Click to set it up'});
    } catch {
        // action API unavailable
    }
    return ok;
}

api.runtime.onInstalled.addListener(details => {
    setupMenus();
    desktopBadge();
    if (details.reason === 'install')
        api.tabs.create({url: api.runtime.getURL('welcome.html')});
});
api.runtime.onStartup?.addListener(() => {
    setupMenus();
    desktopBadge();
});

api.contextMenus.onClicked.addListener(async (info, tab) => {
    if (info.menuItemId === MENU_CAPTURE) {
        capture(tab);
    } else if (info.menuItemId === MENU_IDEA && info.selectionText) {
        try {
            await saveIdea(info.selectionText, tab && tab.url, tab && tab.id);
        } catch {
            if (tab)
                await badge(tab.id, '!', '#e5a50a');
        }
    }
});

api.runtime.onMessage.addListener((msg, sender) => {
    // only our own pages and content scripts
    if (sender.id !== api.runtime.id || !msg || typeof msg.type !== 'string')
        return undefined;
    switch (msg.type) {
    case 'sync':
        return sender.tab ? sync(msg.data, sender.tab) : undefined;
    case 'retry':
        return post('/api/stage', msg.data).then(j => ({ok: true, url: j.url}), e => ({ok: false, error: String(e.message || e)}));
    case 'capture':
        return api.tabs.get(msg.tabId).then(tab => capture(tab));
    case 'desktop':
        return desktopBadge();
    case 'idea':
        return saveIdea(msg.text, msg.url).then(j => j, e => ({ok: false, error: String(e.message || e)}));
    default:
        return undefined;
    }
});
