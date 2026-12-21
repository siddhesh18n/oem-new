/* ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
   NEW ARRIVALS — Product Grid + AJAX Tabs
   ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ */

(function() {
  'use strict';

  const SELECTORS = {
    section: '#newArrivalsSection',
    wrapper: '#naWrapper',
    tabs: '.na-tab',
    sliderWrapper: '.na-slider-wrapper',
    wishlistBtn: '.na-wishlist-btn',
    quickAdd: '.na-quick-add',
  };

  let currentCategory = 'footwear';

  function getCSRFToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute('content') : '';
  }

  function buildCardHTML(product) {
    const price = product.price ? Number(product.price).toLocaleString('en-IN') : '';
    const maxPrice = product.max_price ? Number(product.max_price).toLocaleString('en-IN') : '';
    const mrp = product.mrp ? Number(product.mrp).toLocaleString('en-IN') : '';
    const image = product.image || '/static/images/placeholder-product.svg';
    const hoverImage = product.hover_image || '';
    const discount = product.discount || 0;
    const brand = product.brand || '';
    const productUrl = product.url || '/product/' + encodeURIComponent(product.id) + '/';
    const safeName = escapeHtml(product.name || '');
    const safeBrand = escapeHtml(brand);
    const safeArticle = escapeHtml(product.article || '');
    const safeImage = escapeHtml(image);
    const safeHoverImage = escapeHtml(hoverImage);
    const safeProductUrl = escapeHtml(productUrl);
    const colors = Array.isArray(product.colors) ? product.colors : [];
    const priceLabel = maxPrice && Number(product.max_price) !== Number(product.price)
      ? '₹' + price + ' – ₹' + maxPrice
      : '₹' + price;
    const colorMarkup = colors.length
      ? '<div class="ph-product-colors">' + colors.slice(0, 6).map(function(color) {
          return '<span class="ph-color-dot" style="background:' + escapeHtml(color.hex) + '" title="' + escapeHtml(color.name) + '"></span>';
        }).join('') + '</div>'
      : '';

    return `
      <article class="ph-product-card na-product-card" data-product-id="${escapeHtml(product.id)}" data-product-url="${safeProductUrl}">
          <div class="ph-product-image">
            <a href="${safeProductUrl}">
              <img src="${safeImage}" alt="${safeName}" class="na-card-img na-card-img-primary" loading="lazy">
              ${hoverImage ? `<img src="${safeHoverImage}" alt="${safeName}" class="na-card-img na-card-img-hover ph-product-hover-img" loading="lazy">` : ''}
            </a>
            <button class="ph-product-wishlist na-wishlist-btn" data-product-id="${escapeHtml(product.id)}" title="Add to wishlist" aria-label="Add ${safeName} to wishlist">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                <path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z"/>
              </svg>
            </button>
            <button class="ph-product-quickshop na-quick-add" title="Quick add" aria-label="Quick add ${safeName}">
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
                <line x1="12" y1="5" x2="12" y2="19"/>
                <line x1="5" y1="12" x2="19" y2="12"/>
              </svg>
            </button>
            ${discount ? `<div class="ph-product-badges"><span class="ph-product-badge ph-badge-sale">-${discount}%</span></div>` : ''}
          </div>
          <div class="ph-product-info">
            <div class="ph-product-brand">${safeBrand}</div>
            <h3 class="ph-product-name"><a href="${safeProductUrl}">${safeName}</a></h3>
            ${safeArticle ? `<div class="na-product-article">${safeArticle}</div>` : ''}
            ${colorMarkup}
            <div class="ph-product-price-row">
              <span class="ph-product-price">${priceLabel}</span>
              ${mrp && product.price < product.mrp ? `<span class="ph-product-mrp">₹${mrp}</span><span class="ph-product-discount">(${discount}% OFF)</span>` : ''}
            </div>
          </div>
      </article>
    `;
  }

  function updateSlider(products) {
    const wrapper = document.querySelector(SELECTORS.wrapper);
    if (!wrapper) return;

    wrapper.innerHTML = '';

    if (!products || products.length === 0) {
      wrapper.innerHTML = '<div class="na-empty">No products found</div>';
    } else {
      products.forEach(function(p) {
        wrapper.insertAdjacentHTML('beforeend', buildCardHTML(p));
      });
    }
  }

  function escapeHtml(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function(character) {
      return {
        '&': '&amp;',
        '<': '&lt;',
        '>': '&gt;',
        '"': '&quot;',
        "'": '&#39;',
      }[character];
    });
  }

  function fetchProducts(category) {
    const sliderWrapper = document.querySelector(SELECTORS.sliderWrapper);
    if (sliderWrapper) {
      sliderWrapper.classList.remove('fade-in');
      sliderWrapper.classList.add('fade-out');
    }

    fetch('/api/new-arrivals/?category=' + encodeURIComponent(category), {
      headers: {
        'X-Requested-With': 'XMLHttpRequest',
      },
    })
    .then(function(response) { return response.json(); })
    .then(function(data) {
      updateSlider(data.products || []);
      if (sliderWrapper) {
        sliderWrapper.classList.remove('fade-out');
        sliderWrapper.classList.add('fade-in');
      }
    })
    .catch(function(err) {
      console.error('Failed to fetch new arrivals:', err);
      if (sliderWrapper) {
        sliderWrapper.classList.remove('fade-out');
        sliderWrapper.classList.add('fade-in');
      }
    });
  }

  function handleTabClick(e) {
    const tab = e.currentTarget;
    const category = tab.getAttribute('data-category');
    if (!category || category === currentCategory) return;

    document.querySelectorAll(SELECTORS.tabs).forEach(function(t) {
      t.classList.remove('active');
    });
    tab.classList.add('active');

    currentCategory = category;
    fetchProducts(category);
  }

  function handleWishlistClick(e) {
    const btn = e.currentTarget;
    const productId = btn.getAttribute('data-product-id');
    if (!productId) return;

    fetch('/add-to-wishlist/' + productId + '/', {
      method: 'POST',
      headers: {
        'X-CSRFToken': getCSRFToken(),
        'X-Requested-With': 'XMLHttpRequest',
        'Content-Type': 'application/x-www-form-urlencoded',
      },
    })
    .then(function(response) { return response.json(); })
    .then(function(data) {
      btn.classList.add('active');
      if (typeof window.updateWishlistCount === 'function') {
        window.updateWishlistCount();
      }
      var toastMsg = data.created ? 'Added to wishlist!' : 'Already in wishlist';
      if (typeof window.showToast === 'function') {
        window.showToast(toastMsg, 'success');
      }
    })
    .catch(function(err) {
      console.error('Wishlist error:', err);
    });
  }

  function handleQuickAddClick(e) {
    const btn = e.currentTarget;
    const card = btn.closest('.na-product-card');
    if (!card) return;
    const productId = card.getAttribute('data-product-id');
    const productUrl = card.getAttribute('data-product-url') || '/product/' + encodeURIComponent(productId) + '/';
    if (!productId) return;

    btn.disabled = true;
    btn.innerHTML = '<span class="spinner-border spinner-border-sm"></span>';

    fetch('/get-variant/?product_id=' + productId, {
      headers: { 'X-Requested-With': 'XMLHttpRequest' },
    })
    .then(function(r) { return r.json(); })
    .then(function(data) {
      var bodyData;
      if (data.found) {
        bodyData = JSON.stringify({ variant_id: data.id, quantity: 1 });
      } else {
        bodyData = JSON.stringify({ variant_id: null, quantity: 1 });
      }
      return fetch('/add-to-cart/' + productId + '/', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': getCSRFToken(),
          'X-Requested-With': 'XMLHttpRequest',
        },
        body: bodyData,
      });
    })
    .then(function(r) {
      if (r.redirected) {
        window.location.href = '/login/?next=' + encodeURIComponent(window.location.pathname);
        return null;
      }
      return r.json();
    })
    .then(function(data) {
      if (!data) return;
      if (data.status === 'ok') {
        if (typeof window.showToast === 'function') {
          window.showToast(data.message || 'Added to cart!', 'success');
        }
        var badge = document.getElementById('cart-badge');
        if (badge) {
          badge.textContent = data.cart_count;
          badge.style.display = data.cart_count > 0 ? '' : 'none';
        }
      } else {
        window.location.href = productUrl;
        return;
      }
      btn.disabled = false;
      btn.innerHTML =
        '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">' +
        '<line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>';
    })
    .catch(function() {
      window.location.href = '/login/?next=' + encodeURIComponent(window.location.pathname);
    });
  }

  function bindEvents() {
    document.addEventListener('click', function(e) {
      var target = e.target.closest(SELECTORS.tabs);
      if (target) {
        handleTabClick({ currentTarget: target });
        return;
      }

      target = e.target.closest(SELECTORS.wishlistBtn);
      if (target) {
        e.preventDefault();
        handleWishlistClick({ currentTarget: target });
        return;
      }

      target = e.target.closest(SELECTORS.quickAdd);
      if (target) {
        e.preventDefault();
        handleQuickAddClick({ currentTarget: target });
      }
    });
  }

  function init() {
    bindEvents();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

})();
