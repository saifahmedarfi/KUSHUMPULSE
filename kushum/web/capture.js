'use strict';
(() => {
    const TOKEN = document.querySelector('meta[name="kushum-token"]').content;
    const PORT = document.querySelector('meta[name="kushum-port"]').content;
    const LIST_FIELDS = ['objectives', 'research_questions', 'methodology', 'tech_requirements',
        'progress', 'open_questions', 'next_tasks'];
    const $ = id => document.getElementById(id);
    let raw = null;          // sanitized payload from the server
    let fullRaw = null;      // payload incl. full conversation when a selection was used

    const show = which => {
        for (const id of ['loading', 'paste', 'form', 'done', 'error'])
            $(id).classList.toggle('hidden', id !== which);
    };

    async function api(path, body) {
        const opts = {headers: {'X-Kushum-Token': TOKEN}};
        if (body !== undefined) {
            opts.method = 'POST';
            opts.headers['Content-Type'] = 'application/json';
            opts.body = JSON.stringify(body);
        }
        const r = await fetch(path, opts);
        const data = await r.json().catch(() => ({error: 'Bad response'}));
        if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
        return data;
    }

    function fail(msg) {
        $('error-text').textContent = msg;
        show('error');
    }

    function fill(draft, payload) {
        raw = payload;
        $('f-name').value = draft.name || '';
        $('f-category').value = draft.category || 'General';
        $('f-description').value = draft.description || '';
        for (const f of LIST_FIELDS) $('f-' + f).value = (draft[f] || []).join('\n');
        $('f-conversation_url').value = draft.conversation_url || '';
        const src = draft.source_platform && draft.source_platform !== 'other' ? draft.source_platform : '';
        $('source').textContent = src ? `from ${src}` : '';
        $('source').classList.toggle('hidden', !src);
        const usedSelection = !!(payload && payload.selection);
        $('selection-note').classList.toggle('hidden', !usedSelection);
        $('subtitle').textContent = `Found ${draft.message_count || 0} message${draft.message_count === 1 ? '' : 's'}. Review and edit before saving. Nothing leaves this computer.`;
        show('form');
        $('f-name').focus();
        loadProjects();
    }

    async function loadProjects() {
        try {
            const list = await api('/api/projects');
            const sel = $('f-merge');
            sel.length = 1;
            for (const p of list) {
                const o = document.createElement('option');
                o.value = p.id;
                o.textContent = p.name;
                sel.appendChild(o);
            }
        } catch (e) { /* optional */ }
    }

    async function parsePayload(payload) {
        show('loading');
        try {
            const res = await api('/api/parse', payload);
            fullRaw = payload;
            fill(res.draft, res.raw);
        } catch (e) {
            fail(e.message);
        }
    }

    $('use-full').addEventListener('click', () => {
        const p = Object.assign({}, fullRaw || raw, {selection: ''});
        parsePayload(p);
    });

    $('form').addEventListener('submit', async ev => {
        ev.preventDefault();
        const draft = {
            name: $('f-name').value.trim(),
            category: $('f-category').value.trim() || 'General',
            priority: parseInt($('f-priority').value, 10),
            status: $('f-status').value,
            description: $('f-description').value,
            conversation_url: $('f-conversation_url').value.trim(),
            directory: $('f-directory').value.trim(),
            notes: $('f-notes').value,
            source_platform: (raw && raw.platform) || 'other',
        };
        for (const f of LIST_FIELDS) draft[f] = $('f-' + f).value.split('\n').map(s => s.trim()).filter(Boolean);
        const dl = $('f-deadline').value;
        if (dl) draft.deadline = Math.floor(new Date(dl + 'T23:59:00').getTime() / 1000);
        if (!draft.name && !$('f-merge').value) { $('f-name').focus(); return; }
        $('btn-save').disabled = true;
        try {
            const res = await api('/api/save', {
                draft, raw: raw || {}, merge_into: $('f-merge').value || null, keep_transcript: $('f-keep').checked,
            });
            $('done-title').textContent = res.merged ? `Added to “${res.name}”` : `“${res.name}” saved!`;
            show('done');
        } catch (e) {
            fail(e.message);
        } finally {
            $('btn-save').disabled = false;
        }
    });

    const toPaste = () => show('paste');
    $('btn-paste').addEventListener('click', toPaste);
    $('btn-error-paste').addEventListener('click', toPaste);
    $('btn-cancel').addEventListener('click', () => window.close());
    $('btn-close').addEventListener('click', () => window.close());
    $('btn-another').addEventListener('click', toPaste);
    $('paste-go').addEventListener('click', () => {
        const text = $('paste-text').value.trim();
        if (!text) return;
        parsePayload({text, title: $('paste-title').value, url: $('paste-url').value, platform: 'manual'});
    });

    // --- entry points --------------------------------------------------
    const params = new URLSearchParams(location.search);
    const stage = params.get('stage');
    if (stage) {
        api('/api/stage/' + encodeURIComponent(stage))
            .then(res => { fullRaw = res.raw; fill(res.draft, res.raw); })
            .catch(e => fail(e.message));
        return;
    }
    if (location.hash.startsWith('#data=')) {
        // bookmarklet (small conversations): data travels in the URL fragment, never sent to any server
        let payload = null;
        try { payload = JSON.parse(decodeURIComponent(location.hash.slice(6))); } catch (e) { /* bad */ }
        history.replaceState(null, '', location.pathname + '?via=bookmarklet');
        if (payload) parsePayload(payload); else fail('Could not read the captured conversation.');
        return;
    }
    if (params.get('via') === 'bookmarklet' && window.opener) {
        // bookmarklet (large conversations): handshake via postMessage
        $('loading-text').textContent = 'Waiting for the conversation…';
        const timer = setTimeout(() => fail('No data received from the page. Try “Paste text instead”.'), 8000);
        window.addEventListener('message', ev => {
            if (!ev.data || !ev.data.kushumPayload) return;
            clearTimeout(timer);
            parsePayload(ev.data.kushumPayload);
        });
        window.opener.postMessage({kushumReady: 1}, '*');
        return;
    }
    show('paste');
})();
