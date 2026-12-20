(() => {
  const main = document.querySelector('main[data-live-customer], [data-live-backoffice]');
  if (!main) return;
  const status = main.querySelector('[data-live-status]');
  let running = false;
  main.addEventListener('input', event => {
    const region = event.target.closest('[data-live-region]');
    if (region) region.dataset.liveDirty = 'true';
  });
  async function refresh() {
    if (running || document.hidden) return;
    running = true;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 10000);
    try {
      const response = await fetch(location.href, {
        credentials: 'same-origin', cache: 'no-store', signal: controller.signal
      });
      if (response.status === 403 || response.status === 401) {
        status.textContent = 'Please sign in again to view this account.';
        main.replaceChildren(status);
        if (main.dataset.loginUrl) location.assign(main.dataset.loginUrl);
        return;
      }
      if (response.redirected) {
        if (new URL(response.url).origin === location.origin) location.assign(response.url);
        return;
      }
      if (!response.ok) throw new Error('Account refresh failed');
      const next = new DOMParser().parseFromString(await response.text(), 'text/html');
      if (!next.querySelector('main[data-live-customer], [data-live-backoffice]')) throw new Error('Account unavailable');
      const freshMain = next.querySelector('main[data-live-customer], [data-live-backoffice]');
      if (freshMain.dataset.privacyRevision !== main.dataset.privacyRevision) {
        // Deletion overrides draft preservation: a dirty form must not keep an
        // erased customer's details visible indefinitely.
        location.reload();
        return;
      }
      let editing = false;
      main.querySelectorAll('[data-live-region]').forEach(region => {
        const fresh = next.querySelector(`[data-live-region="${region.dataset.liveRegion}"]`);
        if (!fresh || region.isEqualNode(fresh)) return;
        if (region.dataset.liveDirty || region.contains(document.activeElement) || region.querySelector('details[open]')) {
          editing = true;
          return;
        }
        region.replaceWith(document.importNode(fresh, true));
      });
      status.textContent = editing ? 'Your unsaved details have been kept.' : '';
    } catch {
      status.textContent = 'Connection unavailable — showing the last loaded data.';
    } finally {
      clearTimeout(timeout);
      running = false;
    }
  }
  setInterval(refresh, 15000);
  // Back/forward caches must not preserve a signed-out or deleted account's
  // personal details. Re-fetch under the current session when revisiting.
  addEventListener('pagehide', () => {
    const message = document.createElement('p');
    message.textContent = 'Loading your account…';
    main.replaceChildren(message);
  });
  addEventListener('pageshow', event => { if (event.persisted) location.reload(); });
  addEventListener('focus', refresh);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
})();
