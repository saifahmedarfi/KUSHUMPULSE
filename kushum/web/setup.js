'use strict';
(async () => {
    const PORT = document.querySelector('meta[name="kushum-port"]').content;
    const ORIGIN = `http://127.0.0.1:${PORT}`;
    // newlines survive percent-encoding, so comments in extract.js are harmless
    const src = (await (await fetch('/static/extract.js')).text()).trim().replace(/;\s*$/, '');
    const code = `(()=>{const p=${src};` +
        `const j=JSON.stringify(p);const u='${ORIGIN}/capture';` +
        `if(j.length<1200000){window.open(u+'#data='+encodeURIComponent(j),'_blank');return;}` +
        `const w=window.open(u+'?via=bookmarklet','_blank');` +
        `if(!w){alert('KushumPulse: please allow pop-ups for this site.');return;}` +
        `const h=e=>{if(e.origin==='${ORIGIN}'&&e.data&&e.data.kushumReady){w.postMessage({kushumPayload:p},'${ORIGIN}');removeEventListener('message',h);}};` +
        `addEventListener('message',h);})();void 0`;
    document.getElementById('bookmarklet').href = 'javascript:' + encodeURIComponent(code);
})();
