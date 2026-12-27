/* Auto-sync content script (ChatGPT, Claude, Gemini only).
 * When the conversation on screen stops changing for a few seconds, its text is
 * sent to KushumPulse on this computer (via the background script, to 127.0.0.1).
 * Prepended at build time: const __kushumExtract = () => <extract.js>;
 */
(() => {
    if (window.__kushumAutosync)
        return;
    window.__kushumAutosync = true;
    const api = globalThis.browser ?? globalThis.chrome;
    const CONV_RE = new RegExp([
        '^https://(chatgpt\\.com|chat\\.openai\\.com)/(g/[^/?#]+/)?c/[0-9a-zA-Z-]{8,}',
        '^https://claude\\.ai/chat/[0-9a-fA-F-]{8,}',
        '^https://gemini\\.google\\.com/(u/\\d+/)?(app|gem/[^/?#]+)/[0-9a-fA-F]{6,}',
    ].join('|'));
    const QUIET_MS = 6000;
    let timer = 0;
    let lastSig = '';
    let waits = 0;

    const signature = d => {
        const last = d.messages[d.messages.length - 1];
        return `${d.url}|${d.messages.length}|${last ? `${last.text.length}:${last.text.slice(-160)}` : ''}`;
    };

    async function enabled() {
        try {
            const v = await api.storage.local.get('autoSync');
            return v.autoSync !== false;
        } catch {
            return true;
        }
    }

    async function run() {
        timer = 0;
        if (!CONV_RE.test(location.href) || !(await enabled()))
            return;
        // still generating an answer? wait until it settles
        if (waits < 10 && document.querySelector(
            '[data-is-streaming="true"], [data-testid="stop-button"], button[aria-label="Stop response"], button[aria-label="Stop streaming"]')) {
            waits++;
            schedule();
            return;
        }
        waits = 0;
        let d;
        try {
            d = __kushumExtract(); // eslint-disable-line no-undef
        } catch {
            return;
        }
        if (!d || !Array.isArray(d.messages) || !d.messages.some(m => m.role === 'user'))
            return;
        d.selection = '';
        d.auto = true;
        const sig = signature(d);
        if (sig === lastSig)
            return;
        lastSig = sig;
        try {
            await api.runtime.sendMessage({type: 'sync', data: d});
        } catch {
            lastSig = ''; // retry on the next change
        }
    }

    function schedule() {
        clearTimeout(timer);
        timer = setTimeout(run, QUIET_MS);
    }

    new MutationObserver(schedule).observe(document.documentElement, {childList: true, subtree: true, characterData: true});
    document.addEventListener('visibilitychange', () => {
        if (document.visibilityState === 'hidden' && timer) {
            clearTimeout(timer);
            run();
        }
    });
    schedule();
})();
