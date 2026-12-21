/* ═══════════════════════════════════════════════════════════════════════════
   Abandoned Carts — live refresh
   Re-runs server-side abandonment detection and swaps only the table fragment.
   ═══════════════════════════════════════════════════════════════════════════ */

(function () {
  'use strict';

  var REFRESH_MS = 30000;

  document.addEventListener('DOMContentLoaded', function () {
    var countEl = document.getElementById('abandonedCartsCount');
    if (!document.getElementById('abandonedCartsCard')) return;

    var timer = null;
    var interacting = false;

    function refreshUrl() {
      var url = new URL(window.location.href);
      url.pathname = '/dashboard/abandoned-carts/refresh/';
      url.hash = '';
      url.searchParams.set('_', String(Date.now()));
      return url.toString();
    }

    function schedule(delay) {
      window.clearTimeout(timer);
      timer = window.setTimeout(refresh, delay);
    }

    function refresh() {
      if (document.hidden || interacting) {
        schedule(REFRESH_MS);
        return;
      }

      fetch(refreshUrl(), {
        credentials: 'same-origin',
        cache: 'no-store',
        headers: { 'X-Requested-With': 'XMLHttpRequest' }
      })
        .then(function (response) {
          if (!response.ok) throw new Error('refresh failed');
          return response.json();
        })
        .then(function (data) {
          var current = document.getElementById('abandonedCartsCard');
          if (current && typeof data.html === 'string') {
            var holder = document.createElement('div');
            holder.innerHTML = data.html.trim();
            if (holder.firstElementChild) {
              current.replaceWith(holder.firstElementChild);
            }
          }
          if (countEl && typeof data.total === 'number') {
            countEl.textContent = data.total + ' customer' +
              (data.total === 1 ? '' : 's') + ' with abandoned carts';
          }
        })
        .catch(function () {
          // A transient failure must not stop future polls.
        })
        .then(function () {
          schedule(REFRESH_MS);
        });
    }

    // Don't replace rows while the admin is typing a search or using a row menu.
    document.addEventListener('pointerdown', function (event) {
      if (event.target.closest('.orders-search, .actions-wrap')) {
        interacting = true;
      }
    });
    document.addEventListener('pointerup', function () {
      interacting = false;
    });
    document.addEventListener('visibilitychange', function () {
      if (document.hidden) {
        window.clearTimeout(timer);
      } else {
        schedule(1000);
      }
    });

    schedule(REFRESH_MS);
  });
})();
