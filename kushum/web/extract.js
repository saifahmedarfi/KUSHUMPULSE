/* KushumPulse conversation extractor.
 *
 * Runs ONLY on an explicit user action (toolbar button, context menu,
 * shortcut or bookmarklet) in the current tab. Reads the visible
 * conversation DOM; never touches cookies, storage, credentials or network.
 * The file is a single expression so executeScript() returns its value and
 * the bookmarklet can inline it.
 */
(() => {
    const host = location.hostname;
    const platform = /(^|\.)chatgpt\.com$|(^|\.)chat\.openai\.com$/.test(host) ? 'chatgpt'
        : /(^|\.)claude\.ai$/.test(host) ? 'claude'
        : /(^|\.)gemini\.google\.com$|(^|\.)aistudio\.google\.com$/.test(host) ? 'gemini' : 'other';

    const SKIP = new Set(['BUTTON', 'SVG', 'STYLE', 'SCRIPT', 'NOSCRIPT', 'TEXTAREA', 'SELECT', 'NAV',
        'FORM', 'IMG', 'VIDEO', 'AUDIO', 'CANVAS', 'IFRAME', 'TEMPLATE', 'MAT-ICON', 'HEADER', 'FOOTER']);

    function md(root) {
        const out = [];
        const kids = (n, ctx) => { for (const c of n.childNodes) walk(c, ctx); };
        const walk = (n, ctx) => {
            if (n.nodeType === 3) { out.push(n.nodeValue); return; }
            if (n.nodeType !== 1) return;
            const tag = n.tagName.toUpperCase();
            if (tag === 'INPUT') {
                if (n.type === 'checkbox') out.push(n.checked ? '[x] ' : '[ ] ');
                return;
            }
            if (SKIP.has(tag)) return;
            if (n.getAttribute('aria-hidden') === 'true' || n.hidden) return;
            const cls = typeof n.className === 'string' ? n.className : '';
            if (/\bsr-only\b|visually-hidden|screen-reader/.test(cls)) return;
            if (/^H[1-6]$/.test(tag)) {
                out.push('\n\n' + '#'.repeat(+tag[1]) + ' ');
                kids(n, ctx);
                out.push('\n\n');
                return;
            }
            if (tag === 'PRE') { out.push('\n```\n' + (n.innerText || n.textContent) + '\n```\n'); return; }
            if (tag === 'LI') {
                const p = n.parentElement;
                const ordered = p && p.tagName === 'OL';
                const idx = ordered ? Array.prototype.indexOf.call(p.children, n) + (parseInt(p.getAttribute('start') || '1', 10)) : 0;
                out.push('\n' + '  '.repeat(ctx.depth) + (ordered ? idx + '. ' : '- '));
                kids(n, {depth: ctx.depth + 1});
                return;
            }
            if (tag === 'UL' || tag === 'OL') { out.push('\n'); kids(n, ctx); out.push('\n'); return; }
            if (tag === 'BR') { out.push('\n'); return; }
            if (tag === 'HR') { out.push('\n\n'); return; }
            if (tag === 'STRONG' || tag === 'B') { out.push('**'); kids(n, ctx); out.push('**'); return; }
            if (tag === 'CODE') { out.push('`'); kids(n, ctx); out.push('`'); return; }
            if (tag === 'TABLE') {
                out.push('\n');
                for (const tr of n.querySelectorAll('tr')) {
                    const cells = [...tr.children].map(td => (td.innerText || '').replace(/\s+/g, ' ').trim());
                    out.push('| ' + cells.join(' | ') + ' |\n');
                }
                return;
            }
            const block = /^(P|DIV|SECTION|ARTICLE|BLOCKQUOTE|TR|DD|DT|FIGURE|MAIN)$/.test(tag);
            if (block) out.push('\n');
            kids(n, ctx);
            if (block) out.push('\n');
        };
        walk(root, {depth: 0});
        return out.join('')
            .replace(/\u00a0/g, ' ')
            .replace(/[ \t]+/g, ' ')
            .replace(/ *\n */g, '\n')
            .replace(/(^|\n)((?: {2})*(?:-|\d+\.) )\n+/g, '$1$2')
            .replace(/\*\*\s*\*\*/g, '')
            .replace(/\n{3,}/g, '\n\n')
            .trim();
    }

    function outermost(nodes) {
        const arr = [...nodes];
        return arr.filter(n => !arr.some(o => o !== n && o.contains(n)));
    }

    const messages = [];
    const push = (role, el) => {
        const text = md(el);
        if (text) messages.push({role, text: text.slice(0, 200000)});
    };

    if (platform === 'chatgpt') {
        for (const el of outermost(document.querySelectorAll('[data-message-author-role]')))
            push(el.getAttribute('data-message-author-role') === 'user' ? 'user' : 'assistant', el);
    } else if (platform === 'claude') {
        const sel = '[data-testid="user-message"], [data-testid="assistant-message"], .font-claude-response, .font-claude-message, [data-is-streaming]';
        for (const el of outermost(document.querySelectorAll(sel)))
            push(el.matches('[data-testid="user-message"]') ? 'user' : 'assistant', el);
    } else if (platform === 'gemini') {
        for (const el of document.querySelectorAll('user-query, model-response')) {
            const user = el.tagName.toLowerCase() === 'user-query';
            const inner = el.querySelector(user ? '.query-text, .query-content' : 'message-content, .markdown') || el;
            push(user ? 'user' : 'assistant', inner);
        }
    }
    if (!messages.length) {
        const main = document.querySelector('main') || document.querySelector('[role="main"]') || document.body;
        push('assistant', main);
    }

    let title = document.title || '';
    try {
        if (platform === 'gemini') {
            const t = document.querySelector('.conversation.selected .conversation-title, [data-test-id="conversation-title"], .selected .conversation-title');
            if (t && t.textContent.trim()) title = t.textContent.trim();
        } else if (platform === 'claude') {
            const t = document.querySelector('[data-testid="chat-title-button"], [data-testid="chat-menu-trigger"]');
            if (t && t.textContent.trim()) title = t.textContent.trim();
        }
    } catch (e) { /* keep document.title */ }

    let selection = '';
    try { selection = String(window.getSelection() || '').trim().slice(0, 200000); } catch (e) { /* none */ }

    return {kushum: 1, platform, url: location.href, title, messages, selection, capturedAt: Date.now()};
})()
