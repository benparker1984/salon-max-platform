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
      let response = await fetch(location.href, {
        credentials: 'same-origin', cache: 'no-store', signal: controller.signal
      });
      const pending = response.headers.get('X-SalonMax-Office-Pending');
      if (pending) {
        const resultUrl = response.url;
        if (new URL(pending, location.href).origin !== location.origin) throw new Error('Invalid refresh destination');
        while (!controller.signal.aborted) {
          const check = await fetch(pending, {credentials: 'same-origin', cache: 'no-store', signal: controller.signal});
          if (!check.ok) { response = check; break; }
          if ((await check.json()).ready) {
            response = await fetch(resultUrl, {credentials: 'same-origin', cache: 'no-store', signal: controller.signal});
            break;
          }
          await new Promise(resolve => setTimeout(resolve, 300));
        }
        if (controller.signal.aborted) throw new Error('Refresh timed out');
      }
      if (response.status === 403 || response.status === 401) {
        status.textContent = 'Please sign in again to view this account.';
        main.replaceChildren(status);
        if (main.dataset.loginUrl) location.assign(main.dataset.loginUrl);
        return;
      }
      if (response.redirected && response.headers.get('X-SalonMax-Office-Response') !== '1') {
        if (new URL(response.url).origin === location.origin) location.assign(response.url);
        return;
      }
      if (!response.ok) throw new Error('Account refresh failed');
      const next = new DOMParser().parseFromString(await response.text(), 'text/html');
      if (!next.querySelector('main[data-live-customer], [data-live-backoffice]')) throw new Error('Account unavailable');
      const freshMain = next.querySelector('main[data-live-customer], [data-live-backoffice]');
      if (main.dataset.liveCustomer && main.style && freshMain.style) {
        main.style.cssText = freshMain.style.cssText;
      }
      if (freshMain.dataset.privacyRevision !== main.dataset.privacyRevision) {
        // Deletion overrides draft preservation: a dirty form must not keep an
        // erased customer's details visible indefinitely.
        location.reload();
        return;
      }
      let editing = false;
      main.querySelectorAll('[data-live-region]').forEach(region => {
        const fresh = next.querySelector(`[data-live-region="${region.dataset.liveRegion}"]`);
        const accountCard = region.dataset.liveRegion === 'account-card';
        if (accountCard && fresh) {
          const details = fresh.querySelectorAll('details');
          region.querySelectorAll('details').forEach((item, index) => {
            if (details[index]) details[index].open = item.open;
          });
        }
        if (!fresh || region.isEqualNode(fresh)) return;
        if (region.dataset.liveDirty || region.contains(document.activeElement) || (!accountCard && region.querySelector('details[open]'))) {
          editing = true;
          return;
        }
        region.replaceWith(document.importNode(fresh, true));
        document.dispatchEvent(new CustomEvent('salonmax:region-updated', {detail: {region: region.dataset.liveRegion}}));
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
