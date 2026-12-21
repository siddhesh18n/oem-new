/* ═══════════════════════════════════════════════════════════════════════════
   Order Management — JavaScript
   Three-dot row action menus + search submit helpers.
   ═══════════════════════════════════════════════════════════════════════════ */

(function () {
  'use strict';

  document.addEventListener('DOMContentLoaded', function () {

    // ── Three-dot action menus ───────────────────────────────────────────
    // Delegated so menus still work after a live table refresh replaces rows.
    function closeAllMenus() {
      document.querySelectorAll('.dots-menu.open').forEach(function (m) {
        m.classList.remove('open');
      });
      document.querySelectorAll('.dots-btn.active').forEach(function (b) {
        b.classList.remove('active');
      });
    }

    document.addEventListener('click', function (e) {
      const btn = e.target.closest('.dots-btn');
      if (!btn) {
        if (!e.target.closest('.actions-wrap')) closeAllMenus();
        return;
      }
      e.stopPropagation();
      const wrap = btn.closest('.actions-wrap');
      const menu = wrap ? wrap.querySelector('.dots-menu') : null;
      if (!menu) return;
      const wasOpen = menu.classList.contains('open');
      closeAllMenus();
      // Toggle: clicking an open menu closes it (the old code always reopened it).
      if (!wasOpen) {
        menu.classList.add('open');
        btn.classList.add('active');
      }
    });

    // Close on Escape
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') closeAllMenus();
    });

    // Close when the table is scrolled (works with freshly swapped rows too).
    document.addEventListener('scroll', function (e) {
      if (e.target.closest && e.target.closest('.orders-table-scroll')) {
        closeAllMenus();
      }
    }, true);

    // ── Search: submit on Enter ──────────────────────────────────────────
    const searchInput = document.getElementById('orderSearch');
    if (searchInput) {
      searchInput.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') {
          e.preventDefault();
          this.closest('form').submit();
        }
      });
    }

  });
})();
