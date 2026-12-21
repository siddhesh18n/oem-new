/* Product listing page interactions: view switcher + slide-in filter drawer.
   Filtering and pagination AJAX remain in main.js – this file only adds the
   presentation layer and keeps the drawer state in sync with the existing form. */
(function () {
  'use strict';

  var VIEW_STORAGE_KEY = 'tabProductsViewMode';

  function ready(fn) {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', fn);
    } else {
      fn();
    }
  }

  ready(function () {
    var grid = document.getElementById('products-grid');
    var viewButtons = Array.prototype.slice.call(document.querySelectorAll('[data-pl-view]'));
    var filterButton = document.getElementById('pl-filter-open');
    var drawer = document.getElementById('pl-filter-drawer');
    var backdrop = document.getElementById('pl-filter-backdrop');
    var form = document.getElementById('filter-form');
    var pageInput = document.getElementById('page-input');
    var activeFiltersEl = document.getElementById('pl-active-filters');
    var filterCountEls = Array.prototype.slice.call(document.querySelectorAll('[data-pl-filter-count]'));

    initiateViewSwitcher();
    initiateFilterDrawer();

    function initiateViewSwitcher() {
      if (!grid || !viewButtons.length) return;

      var savedMode = '';
      try {
        savedMode = window.localStorage.getItem(VIEW_STORAGE_KEY) || '';
      } catch (e) {
        savedMode = '';
      }

      setView(savedMode === 'grid' ? 'grid' : 'cards', false);

      viewButtons.forEach(function (button) {
        button.addEventListener('click', function () {
          setView(button.getAttribute('data-pl-view') === 'grid' ? 'grid' : 'cards', true);
        });
      });
    }

    function setView(mode, persist) {
      var isGrid = mode === 'grid';

      grid.classList.toggle('pl-view-grid', isGrid);

      viewButtons.forEach(function (button) {
        var active = (button.getAttribute('data-pl-view') === 'grid') === isGrid;
        button.classList.toggle('is-active', active);
        button.setAttribute('aria-pressed', active ? 'true' : 'false');
      });

      if (persist) {
        try {
          window.localStorage.setItem(VIEW_STORAGE_KEY, isGrid ? 'grid' : 'cards');
        } catch (e) {
          /* Storage may be unavailable – the view still works for this page. */
        }
      }
    }

    function initiateFilterDrawer() {
      if (!drawer || !filterButton) return;

      var closeButtons = Array.prototype.slice.call(drawer.querySelectorAll('[data-pl-close-filter]'));
      var lastFocused = null;
      var isOpen = false;

      filterButton.addEventListener('click', openDrawer);
      closeButtons.forEach(function (button) {
        button.addEventListener('click', closeDrawer);
      });
      if (backdrop) {
        backdrop.addEventListener('click', closeDrawer);
      }

      document.addEventListener('keydown', function (event) {
        if (!isOpen) return;

        if (event.key === 'Escape') {
          event.preventDefault();
          closeDrawer();
        } else if (event.key === 'Tab') {
          keepFocusInside(event);
        }
      });

      if (form) {
        form.addEventListener('submit', function () {
          /* main.js handles the AJAX request. Filters always start at page 1. */
          if (pageInput) pageInput.value = '1';
          window.setTimeout(closeDrawer, 0);
        }, true);

        form.addEventListener('change', function (event) {
          if (event.target && event.target.matches('input[name="main_category"]')) {
            syncSubcategoryVisibility();
          }
          syncFilterState();
        });

        form.addEventListener('input', function (event) {
          if (event.target && (event.target.name === 'min_price' || event.target.name === 'max_price')) {
            syncFilterState();
          }
        });
      }

      var clearButton = drawer.querySelector('[data-pl-clear-filters]');
      if (clearButton) {
        clearButton.addEventListener('click', function () {
          clearFilters();
          if (form) form.requestSubmit();
        });
      }

      var applyButton = drawer.querySelector('[data-pl-apply-filters]');
      if (applyButton) {
        applyButton.addEventListener('click', function () {
          if (pageInput) pageInput.value = '1';
        });
      }

      syncSubcategoryVisibility();
      syncFilterState();

      function openDrawer() {
        if (isOpen) return;
        isOpen = true;
        lastFocused = document.activeElement;

        drawer.inert = false;
        drawer.removeAttribute('inert');
        drawer.classList.add('is-open');
        drawer.setAttribute('aria-hidden', 'false');
        if (backdrop) backdrop.classList.add('is-open');
        document.body.classList.add('pl-drawer-open');
        filterButton.setAttribute('aria-expanded', 'true');

        var closeButton = drawer.querySelector('.pl-drawer-close');
        if (closeButton) {
          window.setTimeout(function () {
            closeButton.focus();
          }, 60);
        }
      }

      function closeDrawer() {
        if (!isOpen) return;
        isOpen = false;

        drawer.classList.remove('is-open');
        drawer.setAttribute('aria-hidden', 'true');
        if (backdrop) backdrop.classList.remove('is-open');
        document.body.classList.remove('pl-drawer-open');
        filterButton.setAttribute('aria-expanded', 'false');

        if (lastFocused && typeof lastFocused.focus === 'function') {
          lastFocused.focus();
        } else {
          filterButton.focus();
        }

        drawer.setAttribute('inert', '');
      }

      function keepFocusInside(event) {
        var focusable = Array.prototype.slice.call(
          drawer.querySelectorAll('button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])')
        ).filter(function (element) {
          return element.offsetParent !== null;
        });

        if (!focusable.length) return;

        var first = focusable[0];
        var last = focusable[focusable.length - 1];

        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }

      function clearFilters() {
        if (!form) return;

        form.querySelectorAll('input[type="checkbox"][name]').forEach(function (checkbox) {
          checkbox.checked = false;
        });
        form.querySelectorAll('input[name="min_price"], input[name="max_price"]').forEach(function (input) {
          input.value = '';
        });
        if (pageInput) pageInput.value = '1';

        syncSubcategoryVisibility();
        syncFilterState();
      }
    }

    function checkboxValues(name) {
      if (!form) return [];
      return Array.prototype.slice.call(form.querySelectorAll('input[type="checkbox"][name="' + name + '"]:checked'))
        .map(function (checkbox) {
          return checkbox.value;
        });
    }

    function syncSubcategoryVisibility() {
      if (!form) return;

      var selectedMainCategories = checkboxValues('main_category');
      var subcategoryChecks = form.querySelectorAll('input[name="category"]');

      subcategoryChecks.forEach(function (checkbox) {
        var row = checkbox.closest('.pl-subcategory-item');
        if (!row) return;

        var mainCategory = row.getAttribute('data-main-cat');
        var visible = !selectedMainCategories.length || selectedMainCategories.indexOf(mainCategory) !== -1;
        row.hidden = !visible;

        if (!visible && checkbox.checked) {
          checkbox.checked = false;
        }
      });
    }

    function syncFilterState() {
      if (!form) return;

      var items = selectedFilterItems();
      renderActiveFilters(items);
      updateFilterCount(items.length);
    }

    function selectedFilterItems() {
      var items = [];

      form.querySelectorAll('input[type="checkbox"][name]:checked').forEach(function (checkbox) {
        var details = checkbox.closest('.pl-accordion');
        var summaryText = details ? details.querySelector('summary span') : null;
        var group = summaryText ? summaryText.textContent.trim() : '';
        var labelNode = checkbox.closest('.pl-check');
        var valueNode = labelNode ? labelNode.querySelector('.pl-check-text') : null;
        var value = valueNode ? valueNode.textContent.trim() : checkbox.value;

        items.push({
          type: 'checkbox',
          input: checkbox,
          group: group,
          value: value,
          label: group ? group + ': ' + value : value
        });
      });

      var minPrice = form.querySelector('input[name="min_price"]');
      var maxPrice = form.querySelector('input[name="max_price"]');

      if ((minPrice && minPrice.value !== '') || (maxPrice && maxPrice.value !== '')) {
        var minValue = minPrice ? minPrice.value : '';
        var maxValue = maxPrice ? maxPrice.value : '';
        var priceLabel = minValue && maxValue
          ? 'Price: ₹' + minValue + ' – ₹' + maxValue
          : (minValue ? 'Price: ₹' + minValue + '+' : 'Price: up to ₹' + maxValue);

        items.push({
          type: 'price',
          minInput: minPrice,
          maxInput: maxPrice,
          group: 'Price',
          value: priceLabel.replace(/^Price:\s*/, ''),
          label: priceLabel
        });
      }

      return items;
    }

    function renderActiveFilters(items) {
      if (!activeFiltersEl) return;

      activeFiltersEl.innerHTML = '';

      items.forEach(function (item) {
        var chip = document.createElement('span');
        chip.className = 'pl-filter-chip';

        var text = document.createElement('span');
        text.textContent = item.label;
        chip.appendChild(text);

        var remove = document.createElement('button');
        remove.type = 'button';
        remove.setAttribute('aria-label', 'Remove ' + item.label);
        remove.innerHTML = '<svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round"><line x1="5" y1="5" x2="19" y2="19"/><line x1="19" y1="5" x2="5" y2="19"/></svg>';
        remove.addEventListener('click', function () {
          if (item.type === 'price') {
            if (item.minInput) item.minInput.value = '';
            if (item.maxInput) item.maxInput.value = '';
          } else if (item.input) {
            item.input.checked = false;
          }
          syncSubcategoryVisibility();
          syncFilterState();
        });

        chip.appendChild(remove);
        activeFiltersEl.appendChild(chip);
      });
    }

    function updateFilterCount(count) {
      filterCountEls.forEach(function (el) {
        el.textContent = String(count);
        el.classList.toggle('is-visible', count > 0);
      });

      var drawerCount = document.getElementById('pl-drawer-filter-count');
      if (drawerCount) drawerCount.textContent = String(count);

      if (filterButton) {
        filterButton.setAttribute(
          'aria-label',
          count > 0 ? 'Open filters, ' + count + ' selected' : 'Open filters'
        );
        filterButton.classList.toggle('has-active-filters', count > 0);
      }
    }
  });
})();
