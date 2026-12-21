/* ═══════════════════════════════════════════════════════════════════════════
   Global OWNEATMART page loader — hide after the document is ready.
   The inline failsafe in the include hides it even if this file fails to load.
   ═══════════════════════════════════════════════════════════════════════════ */

(function () {
  'use strict';

  function hideLoader() {
    var loader = document.getElementById('tabSportsPageLoader');
    if (!loader || loader.classList.contains('is-hidden')) return;
    loader.classList.add('is-hidden');
    document.documentElement.classList.remove('ts-page-loading');
    window.setTimeout(function () {
      if (loader.parentNode) loader.parentNode.removeChild(loader);
    }, 400);
  }

  function arm() {
    // Keep the animation visible briefly so it reads as intentional, not a flash.
    window.setTimeout(hideLoader, 450);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', arm, { once: true });
  } else {
    arm();
  }

  // If the browser restores a cached page (bfcache), make sure it is not stuck.
  window.addEventListener('pageshow', function (event) {
    if (event.persisted) hideLoader();
  });
})();
