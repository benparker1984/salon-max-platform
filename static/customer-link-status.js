(() => {
  const panel = document.querySelector('[data-link-monitor]');
  const message = document.querySelector('[data-link-progress]');
  if (!panel || !message) return;
  let stopped = false;
  const hideQR = () => document.querySelectorAll('[data-private-link-qr]').forEach(image => { image.hidden = true; });
  const expire = () => { stopped = true; hideQR(); const replacement = document.querySelector('[data-replace-link]'); if (replacement) replacement.open = true; message.textContent = 'QR expired or replaced. Tick the identity check and generate a new code before scanning again.'; };
  async function check() {
    if (stopped) return;
    if (Date.parse(panel.dataset.expires) <= Date.now()) { expire(); return; }
    try {
      const response = await fetch(panel.dataset.statusUrl, { credentials: 'same-origin', cache: 'no-store', redirect: 'error' });
      if (response.status === 410) { expire(); return; }
      if (!response.ok) throw new Error('Unavailable');
      const result = await response.json();
      if (!result.ok) throw new Error('Unavailable');
      if (result.state === 'linked') { stopped = true; hideQR(); message.textContent = 'Account linked successfully. The customer can now see their existing balance. No minutes were added or moved.'; return; }
      if (result.state === 'awaiting_staff') message.textContent = 'Phone request received. This older code needs staff confirmation below, or a fresh identity-checked QR.';
      else if (result.opened_at) message.textContent = 'QR opened on the phone. The customer needs to complete their login or tap Open my account.';
      else message.textContent = (result.verified ? 'Identity checked. ' : 'Staff approval will be required. ') + 'Waiting for this QR to open on the phone.';
    } catch (_) { message.textContent = 'Unable to check phone progress. Check the connection; do not assume the account is linked.'; }
    if (!stopped) window.setTimeout(check, 4000);
  }
  check();
})();
