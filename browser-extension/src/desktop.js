/* KushumPulse for Firefox: finding the desktop app.
 *
 * A Firefox add-on can't install software, so the desktop app (the floating cat,
 * reminders, the project tracker) is installed with one line in a terminal. These
 * helpers check whether it is running on this computer and keep checking, so the
 * welcome page and the popup switch to "connected" by themselves once it is.
 * Nothing needs pairing: the app answers browser add-ons on 127.0.0.1 only.
 */
/* exported KUSHUM_INSTALL, kushumHealth, watchDesktop, copyInstall */
const KUSHUM_INSTALL =
    'curl -fsSL https://raw.githubusercontent.com/saifahmedarfi/KUSHUMPULSE/main/get.sh | KUSHUM_FROM=firefox bash';

async function kushumPort() {
    const api = globalThis.browser ?? globalThis.chrome;
    try {
        const v = await api.storage.local.get('port');
        const p = Number(v.port);
        return Number.isInteger(p) && p > 1024 && p < 65536 ? p : 47321;
    } catch {
        return 47321;
    }
}

// {ok: true, version} when the desktop app answers, null otherwise
async function kushumHealth(timeoutMs = 2500) {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), timeoutMs);
    try {
        const r = await fetch(`http://127.0.0.1:${await kushumPort()}/api/health`,
            {cache: 'no-store', credentials: 'omit', signal: ctl.signal});
        const j = await r.json();
        return j && j.ok ? j : null;
    } catch {
        return null;
    } finally {
        clearTimeout(timer);
    }
}

// calls onChange(health_or_null) now and whenever the answer changes; returns stop()
function watchDesktop(onChange, everyMs = 3000) {
    let last, stopped = false, id = 0;
    const tick = async () => {
        const h = await kushumHealth();
        if (stopped)
            return;
        const key = h ? `ok:${h.version}` : 'missing';
        if (key !== last) {
            last = key;
            onChange(h);
        }
        id = setTimeout(tick, everyMs);
    };
    tick();
    return () => {
        stopped = true;
        clearTimeout(id);
    };
}

async function copyInstall(button) {
    const label = button.textContent;
    try {
        await navigator.clipboard.writeText(KUSHUM_INSTALL);
        button.textContent = 'Copied ✓';
    } catch {
        button.textContent = 'Select the line and copy it';
    }
    setTimeout(() => {
        button.textContent = label;
    }, 2500);
}
