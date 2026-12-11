import RFB from '/novnc/core/rfb.js';

const status = document.querySelector('#status');
const paste = document.querySelector('#paste');
let rfb;
let connecting = false;

async function connect() {
  if (connecting) return;
  connecting = true;
  paste.disabled = true;
  status.textContent = 'Connecting…';
  try {
    const token = location.hash.slice(1);
    if (token) {
      history.replaceState(null, '', location.pathname);
      const response = await fetch('/unlock', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({token})
      });
      if (!response.ok) throw new Error('Open the private sign-in link again.');
    }
    const response = await fetch('/connection');
    if (!response.ok) throw new Error('Open the private sign-in link to connect.');
    const credentials = await response.json();
    if (rfb) rfb.disconnect();
    document.querySelector('#screen').replaceChildren();
    const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
    rfb = new RFB(document.querySelector('#screen'), `${protocol}//${location.host}/screen`, {credentials});
    rfb.scaleViewport = true;
    rfb.resizeSession = false;
    rfb.addEventListener('connect', () => {
      status.textContent = 'Connected · You control this browser';
      paste.disabled = false;
    });
    rfb.addEventListener('disconnect', () => {
      status.textContent = 'Disconnected. Reconnect to continue.';
      paste.disabled = true;
    });
    rfb.addEventListener('securityfailure', () => {
      status.textContent = 'Connection authentication failed. Open the private link again.';
    });
  } catch (error) {
    status.textContent = error.message;
  } finally {
    connecting = false;
  }
}

paste.addEventListener('click', async () => {
  try {
    const text = await navigator.clipboard.readText();
    rfb.clipboardPasteFrom(text);
    rfb.focus();
    await new Promise(resolve => setTimeout(resolve, 200));
    rfb.sendKey(0xffe3, 'ControlLeft', true);
    rfb.sendKey(0x76, 'KeyV');
    rfb.sendKey(0xffe3, 'ControlLeft', false);
  } catch {
    status.textContent = 'Clipboard access was denied. Type directly into the browser instead.';
  }
});
document.querySelector('#reconnect').addEventListener('click', connect);
await connect();
