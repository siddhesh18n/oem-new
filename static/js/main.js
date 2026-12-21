$(document).ready(function() {
    // Bootstrap 5 does not provide jQuery plugin methods; ignore if missing
    try { $('[data-bs-toggle="tooltip"]').tooltip(); } catch (e) {}
    try { $('[data-bs-toggle="popover"]').popover(); } catch (e) {}
    initializeFormValidation();
    initializeCartValidation();
    initializeSearch();
    initializeWishlist();
    initializeSmoothScrolling();
    initializeLazyLoading();
    initializeImageZoom();
    initializeVariantAjax();
    initializeAjaxFilters();
    initializePagination();
});

function initializeFormValidation() {
    $('#id_password1').on('input', function() {
        const password = $(this).val();
        const strength = calculatePasswordStrength(password);
        updatePasswordStrengthIndicator(strength);
    });
    $('#id_email').on('blur', function() {
        const email = $(this).val();
        if (email && !isValidEmail(email)) {
            showFieldError($(this), 'Please enter a valid email address');
        } else {
            clearFieldError($(this));
        }
    });
    $('#id_phone').on('blur', function() {
        const phone = $(this).val();
        if (phone && !isValidPhone(phone)) {
            showFieldError($(this), 'Please enter a valid phone number');
        } else {
            clearFieldError($(this));
        }
    });
}

function calculatePasswordStrength(password) {
    let strength = 0;
    if (password.length >= 8) strength++;
    if (password.length >= 12) strength++;
    if (/[a-z]/.test(password)) strength++;
    if (/[A-Z]/.test(password)) strength++;
    if (/[0-9]/.test(password)) strength++;
    if (/[^a-zA-Z0-9]/.test(password)) strength++;
    return Math.min(strength, 5);
}

function updatePasswordStrengthIndicator(strength) {
    const indicator = $('.password-strength');
    indicator.removeClass('strength-weak strength-fair strength-good strength-strong');
    if (strength === 0) return;
    if (strength <= 2) indicator.addClass('strength-weak').text('Weak');
    else if (strength === 3) indicator.addClass('strength-fair').text('Fair');
    else if (strength === 4) indicator.addClass('strength-good').text('Good');
    else indicator.addClass('strength-strong').text('Strong');
}

function isValidEmail(email) {
    return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email);
}

function isValidPhone(phone) {
    return /^[\+]?[1-9][\d]{0,15}$/.test(phone.replace(/[\s\-\(\)]/g, ''));
}

function showFieldError(field, message) {
    field.addClass('is-invalid');
    let errorDiv = field.siblings('.invalid-feedback');
    if (errorDiv.length === 0) {
        errorDiv = $('<div class="invalid-feedback"></div>').insertAfter(field);
    }
    errorDiv.text(message);
}

function clearFieldError(field) {
    field.removeClass('is-invalid');
    field.siblings('.invalid-feedback').remove();
}

function initializeCartValidation() {
    $('.cart-quantity-btn').on('click', function() {
        const btn = $(this);
        const form = btn.closest('form');
        const quantitySpan = form.find('.cart-quantity');
        const currentQuantity = parseInt(quantitySpan.text());
        const action = btn.data('action');
        validateStockBeforeUpdate(form, currentQuantity, action);
    });
}

function validateStockBeforeUpdate(form, currentQuantity, action) {
    const maxStock = form.data('max-stock');
    let newQuantity = currentQuantity;
    if (action === 'increase') newQuantity++;
    if (action === 'decrease') newQuantity--;
    if (newQuantity > maxStock) {
        showToast('Cannot add more items. Stock limit reached.', 'warning');
        return false;
    }
    return true;
}

function initializeSearch() {
    const searchInput = $('input[name="q"]');
    let searchTimeout;
    searchInput.on('input', function() {
        clearTimeout(searchTimeout);
        const query = $(this).val();
        if (query.length >= 2) {
            searchTimeout = setTimeout(() => {
                performSearch(query);
            }, 500);
        }
    });
}

function performSearch(query) {
    console.log('Searching for:', query);
}

function initializeWishlist() {
    $(document).on('click', '.wishlist-btn', function(e) {
        e.preventDefault();
        const btn = $(this);
        const productId = btn.data('product-id');
        toggleWishlist(productId, btn);
    });
}

function toggleWishlist(productId, btn) {
    $.ajax({
        url: '/add-to-wishlist/' + productId + '/',
        method: 'POST',
        headers: {'X-CSRFToken': getCSRFToken(), 'X-Requested-With': 'XMLHttpRequest'},
        success: function(response) {
            if (btn) {
                btn = $(btn);
                // Wishlist add is idempotent: the item is in the wishlist
                // whether it was just created or already existed.
                btn.addClass('active');
                btn.find('i').removeClass('far').addClass('fas');
            }
            updateWishlistCount();
            showToast(response.created ? 'Added to wishlist!' : 'Already in wishlist', 'success');
        }
    });
}

function handleQuickAddFromCard(productId, btn) {
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner-border spinner-border-sm"></span>';

    /* ── Fly image to cart ── */
    var card = btn.closest('.ph-product-card') || btn.closest('.na-card');
    var productImg = card ? (card.querySelector('.na-card-img-primary') || card.querySelector('.ph-product-image img') || card.querySelector('.na-card-img')) : null;
    var cartIcon = document.querySelector('.navbar-icons a[href="/cart/"]') || document.querySelector('a[href="/cart/"]');
    var flyClone = null;
    var imgRect, cartRect;

    if (productImg && cartIcon) {
        imgRect = productImg.getBoundingClientRect();
        cartRect = cartIcon.getBoundingClientRect();
        flyClone = productImg.cloneNode(true);
        flyClone.classList.add('fly-image');
        flyClone.style.left = imgRect.left + 'px';
        flyClone.style.top = imgRect.top + 'px';
        flyClone.style.width = imgRect.width + 'px';
        flyClone.style.height = imgRect.height + 'px';
        document.body.appendChild(flyClone);
        requestAnimationFrame(function() {
            flyClone.style.left = (cartRect.left + cartRect.width / 2 - 45) + 'px';
            flyClone.style.top = (cartRect.top + cartRect.height / 2 - 45) + 'px';
            flyClone.style.width = '30px';
            flyClone.style.height = '30px';
            flyClone.style.opacity = '0.3';
            flyClone.style.borderRadius = '50%';
        });
    }

    fetch('/get-variant/?product_id=' + productId + '&t=' + Date.now(), {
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
        if (flyClone) flyClone.remove();
        window.location.href = '/login/?next=' + encodeURIComponent(window.location.pathname);
        return null;
      }
      return r.json();
    })
    .then(function(data) {
      if (!data) return;
      if (data.status === 'ok') {
        /* Remove fly clone after animation */
        setTimeout(function() { if (flyClone) flyClone.remove(); }, 850);

        /* Bounce the cart icon */
        if (cartIcon) {
            cartIcon.classList.add('cart-bounce');
            cartIcon.classList.add('cart-pulse');
            setTimeout(function() {
                cartIcon.classList.remove('cart-bounce');
                cartIcon.classList.remove('cart-pulse');
            }, 600);
        }

        showToast(data.message || 'Added to cart!', 'success');
        var badge = document.getElementById('cart-badge');
        if (badge) {
          badge.textContent = data.cart_count;
          badge.style.display = data.cart_count > 0 ? '' : 'none';
        }
        btn.disabled = false;
        btn.innerHTML =
          '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">' +
          '<line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>';
      } else {
        if (flyClone) flyClone.remove();
        window.location.href = '/product/' + productId + '/';
      }
    })
    .catch(function() {
      if (flyClone) flyClone.remove();
      window.location.href = '/login/?next=' + encodeURIComponent(window.location.pathname);
    });
}

function getCSRFToken() {
    return $('input[name="csrfmiddlewaretoken"]').val() || 
           document.querySelector('meta[name="csrf-token"]')?.getAttribute('content') || '';
}

function updateWishlistCount() {
    $.get('/wishlist-count/').done(function(data) {
        var badge = document.getElementById('wishlist-badge');
        if (badge) {
            badge.textContent = data.count;
            badge.style.display = data.count > 0 ? '' : 'none';
        }
    });
}

function initializeSmoothScrolling() {
    $('a[href^="#"]').on('click', function(e) {
        e.preventDefault();
        const target = $(this.getAttribute('href'));
        if (target.length) {
            $('html, body').animate({ scrollTop: target.offset().top - 80 }, 800);
        }
    });
}

function initializeLazyLoading() {
    if ('IntersectionObserver' in window) {
        const lazyImageObserver = new IntersectionObserver(function(entries) {
            entries.forEach(function(entry) {
                if (entry.isIntersecting) {
                    const lazyImage = entry.target;
                    lazyImage.src = lazyImage.dataset.src;
                    lazyImage.classList.remove('lazy');
                    lazyImageObserver.unobserve(lazyImage);
                }
            });
        });
        $('img.lazy').each(function() {
            lazyImageObserver.observe(this);
        });
    }
}

function initializeImageZoom() {
    const container = document.querySelector('.image-zoom-container');
    if (!container) return;
    const img = container.querySelector('img');
    if (!img) return;
    container.addEventListener('mousemove', function(e) {
        const rect = container.getBoundingClientRect();
        const x = ((e.clientX - rect.left) / rect.width) * 100;
        const y = ((e.clientY - rect.top) / rect.height) * 100;
        img.style.transformOrigin = x + '% ' + y + '%';
        img.style.transform = 'scale(1.5)';
    });
    container.addEventListener('mouseleave', function() {
        img.style.transform = 'scale(1)';
    });
}

function initializeVariantAjax() {
    $(document).on('click', '.color-swatch-btn', function() {
        var btn = $(this);
        var productId = btn.closest('[data-product-id]').data('product-id') || $('#product-id').val();
        var colorId = btn.data('color-id');
        if (!productId || !colorId) return;
        fetchVariantData(productId, colorId, null, btn);
    });

    $(document).on('click', '.size-btn:not(.oos)', function() {
        var btn = $(this);
        var productId = btn.closest('[data-product-id]').data('product-id') || $('#product-id').val();
        var colorId = $('.color-swatch-btn.active').data('color-id');
        var sizeId = btn.data('size-id');
        if (!productId || !colorId || !sizeId) return;
        fetchVariantData(productId, colorId, sizeId, null);
    });
}

function fetchVariantData(productId, colorId, sizeId, colorBtn) {
    var params = { product_id: productId };
    if (colorId) params.color_id = colorId;
    if (sizeId) params.size_id = sizeId;

    $.ajax({
        url: '/get-variant/',
        data: params,
        success: function(data) {
            if (!data.found) return;
            updateVariantUI(data, colorBtn);
        },
        error: function() {
            console.error('Variant fetch failed');
        }
    });
}

function updateVariantUI(data, colorBtn) {
    $('#variant-price').text('₹' + parseFloat(data.price).toLocaleString('en-IN'));
    var mrpEl = $('#variant-mrp');
    var discEl = $('#variant-discount');
    var discBadge = $('#discount-badge-main');
    if (parseFloat(data.mrp) > parseFloat(data.price)) {
        mrpEl.text('₹' + parseFloat(data.mrp).toLocaleString('en-IN')).show();
        discEl.text('-' + data.discount + '%').show();
        if (discBadge.length) discBadge.text('-' + data.discount + '%').show();
    } else {
        mrpEl.hide();
        discEl.hide();
        if (discBadge.length) discBadge.hide();
    }

    var stockNum = parseInt(data.stock);
    var stockDot = $('#stock-indicator');
    var stockText = $('#stock-text');
    if (stockNum > 0) {
        stockDot.css('background', '#198754');
        stockText.text(stockNum > 10 ? 'In Stock' : 'Only ' + stockNum + ' left');
    } else {
        stockDot.css('background', '#dc3545');
        stockText.text('Out of Stock');
    }

    $('#sku-text').text(data.sku);
    $('#variant-barcode').text(data.barcode || '-');

    var cartBtn = $('#add-to-cart-btn');
    if (cartBtn.length) {
        var base = cartBtn.attr('href').split('?')[0];
        cartBtn.attr('href', base + '?variant_id=' + data.id);
        if (stockNum > 0) {
            cartBtn.removeClass('disabled').css({ pointerEvents: 'auto', opacity: '1' });
        } else {
            cartBtn.addClass('disabled').css({ pointerEvents: 'none', opacity: '0.5' });
        }
    }

    // Image
    if (data.image) {
        $('#main-image').attr('src', data.image);
    }
    if (data.images && data.images.length > 0 && typeof renderThumbnails === 'function') {
        renderThumbnails(data.images);
    }

    // Color swatch active state
    if (colorBtn) {
        $('.color-swatch-btn').removeClass('active').find('i').hide();
        colorBtn.addClass('active');
        colorBtn.find('i').show();
        $('#selected-color-label').text(colorBtn.data('color-name'));
    }

    // Size buttons: rebuild from available_sizes
    if (data.available_sizes && data.available_sizes.length > 0) {
        renderSizesFromData(data.available_sizes);
    }
}

function renderSizesFromData(sizes) {
    var container = $('#size-options');
    if (!container.length) return;
    container.empty();
    $('#selected-size-label').text('Select');
    $.each(sizes, function(i, s) {
        var btn = $('<button type="button" class="size-btn btn btn-outline-secondary"></button>');
        btn.attr('data-size-id', s.id);
        btn.attr('data-size-name', s.name);
        btn.text(s.name);
        if (!s.available) btn.addClass('oos');
        container.append(btn);
    });
    var firstAvail = container.find('.size-btn:not(.oos)').first();
    if (firstAvail.length) firstAvail.click();
}

function initializeAjaxFilters() {
    // Intercept form submit — no page refresh
    $('#filter-form').on('submit', function(e) {
        e.preventDefault();
        applyFilters();
    });

    // Dropdown selects: trigger AJAX immediately
    $('#filter-form').on('change', '.filter-select', function() {
        $('#page-input').val('1');
        applyFilters();
    });

    // Sort select: update hidden input and trigger AJAX
    $('#sort-select').on('change', function() {
        $('#sort-hidden').val($(this).val());
        $('#page-input').val('1');
        applyFilters();
    });

    // Price range: debounced AJAX on input
    let priceTimeout;
    $('#filter-form').on('input', '.filter-input', function() {
        clearTimeout(priceTimeout);
        priceTimeout = setTimeout(function() {
            $('#page-input').val('1');
            applyFilters();
        }, 600);
    });
}

function initializePagination() {
    $(document).on('click', '.pagination-link', function(e) {
        e.preventDefault();
        const page = $(this).data('page');
        $('#page-input').val(page);
        applyFilters();
    });
}

function applyFilters() {
    const formData = $('#filter-form').serialize();
    fetchProducts(formData);
}

function fetchProducts(formData) {
    $.ajax({
        url: window.location.pathname,
        data: formData,
        headers: {'X-Requested-With': 'XMLHttpRequest'},
        beforeSend: function() {
            $('#products-grid').css('opacity', '0.5');
            $('#loading-spinner').show();
        },
        success: function(data) {
            renderProductGrid(data);
            renderPagination(data);
            renderSubCategoryFilter(data);
            renderMainCategoryFilter(data);
            $('#product-count').text(data.count + ' products');
            updateBrowserUrl(formData);
        },
        complete: function() {
            $('#products-grid').css('opacity', '1');
            $('#loading-spinner').hide();
        }
    });
}

function renderSubCategoryFilter(data) {
    if (!data.subcategories) return;
    var select = $('#sub-category-select');
    if (!select.length) return;
    var currentVal = select.val();
    var selectedMainCat = $('#main-category-select').val();
    var html = '<option value="">All</option>';
    data.subcategories.forEach(function(sc) {
        if (selectedMainCat && sc.main_category_id != selectedMainCat) return;
        var sel = (currentVal == sc.id) ? 'selected' : '';
        html += '<option value="' + sc.id + '" data-main-cat="' + sc.main_category_id + '" ' + sel + '>' + $('<div>').text(sc.name).html() + '</option>';
    });
    select.html(html);
}

function renderMainCategoryFilter(data) {
    if (!data.main_categories) return;
    var select = $('#main-category-select');
    if (!select.length) return;
    var currentVal = select.val();
    var html = '<option value="">All Categories</option>';
    data.main_categories.forEach(function(mc) {
        var sel = (currentVal == mc.id) ? 'selected' : '';
        html += '<option value="' + mc.id + '" ' + sel + '>' + $('<div>').text(mc.name).html() + '</option>';
    });
    select.html(html);
}

function updateBrowserUrl(formData) {
    const url = window.location.pathname + '?' + formData;
    window.history.pushState({}, '', url);
}

function renderProductGrid(data) {
    var grid = $('#products-grid');
    grid.empty();
    if (data.count === 0) {
        grid.html(
            '<div class="col-12 text-center py-5">' +
            '<div class="mb-4"><i class="fas fa-search fa-4x text-muted"></i></div>' +
            '<h3 class="text-muted">No Products Found</h3>' +
            '<p class="text-muted mb-4">Try adjusting your filters</p>' +
            '</div>'
        );
        return;
    }
    // Prefer the server-rendered card HTML so AJAX pages (page 2, filters,
    // sorting) use exactly the same card template/logic as the initial page.
    if (Array.isArray(data.products_html) && data.products_html.length) {
        grid.html(data.products_html.join(''));
        return;
    }
    data.products.forEach(function(p) {
        var fmt = function(amount) {
            return new Intl.NumberFormat('en-IN').format(Math.round(amount));
        };

        var priceHtml;
        if (p.max_price) {
            priceHtml = '<span class="ph-product-price">\u20B9' + fmt(p.price) + ' &ndash; \u20B9' + fmt(p.max_price) + '</span>';
        } else {
            priceHtml = '<span class="ph-product-price">\u20B9' + fmt(p.price) + '</span>';
        }

        var mrpHtml = '';
        if (p.mrp > p.price) {
            mrpHtml = '<span class="ph-product-mrp">\u20B9' + fmt(p.mrp) + '</span>' +
                '<span class="ph-product-discount">-' + p.discount + '%</span>';
        }

        var colorsHtml = '';
        if (p.colors && p.colors.length > 0) {
            colorsHtml = '<div class="ph-product-colors">';
            p.colors.slice(0, 6).forEach(function(c) {
                colorsHtml += '<span class="ph-color-dot" style="background:' + c.hex + ';" title="' + $('<div>').text(c.name).html() + '"></span>';
            });
            if (p.colors.length > 6) {
                colorsHtml += '<small style="color:var(--ph-text-muted);margin-left:2px;">+' + (p.colors.length - 6) + '</small>';
            }
            colorsHtml += '</div>';
        }

        var hoverImgHtml = p.hover_image ? '<img src="' + p.hover_image + '" alt="' + $('<div>').text(p.name).html() + '" class="ph-product-hover-img" loading="lazy">' : '';
        var discountBadge = p.discount ? '<div class="ph-product-badges"><span class="ph-product-badge ph-badge-sale">-' + p.discount + '%</span></div>' : '';

        var item = $(
            '<div class="col-xl-3 col-lg-3 col-md-4 col-sm-6 col-6 product-item">' +
            '<div class="ph-product-card" data-product-id="' + p.id + '">' +
            '<div class="ph-product-image">' +
            '<a href="/product/' + p.id + '/">' +
            '<img src="' + (p.image || '/static/images/placeholder-product.svg') + '" alt="' + $('<div>').text(p.name).html() + '" loading="lazy">' +
            hoverImgHtml +
            '</a>' +
            '<button class="ph-product-wishlist" onclick="event.preventDefault();toggleWishlist(' + p.id + ', this)" title="Add to wishlist">' +
            '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z"/></svg>' +
            '</button>' +
            '<button class="ph-product-quickshop" onclick="event.preventDefault();handleQuickAddFromCard(' + p.id + ', this)" title="Quick add">' +
            '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>' +
            '</button>' +
            discountBadge +
            '</div>' +
            '<div class="ph-product-info">' +
            '<div class="ph-product-brand">' + $('<div>').text(p.brand).html() + '</div>' +
            '<div class="ph-product-name"><a href="/product/' + p.id + '/">' + $('<div>').text(p.name).html() + '</a></div>' +
            '<div class="ph-product-price-row">' +
            priceHtml + mrpHtml +
            '</div>' +
            colorsHtml +
            '</div>' +
            '</div></div>'
        );
        grid.append(item);
    });
}

function renderPagination(data) {
    var section = $('#pagination-section');
    if (!data.num_pages || data.num_pages <= 1) {
        section.empty();
        return;
    }
    var current = data.current_page;
    var total = data.num_pages;
    var s = 'display:flex;align-items:center;justify-content:center;min-width:40px;height:40px;border:1px solid var(--ph-border);border-radius:999px;font-size:13px;font-weight:500;text-decoration:none;color:var(--ph-text);transition:all 0.2s ease;';
    var active = 'display:flex;align-items:center;justify-content:center;min-width:40px;height:40px;border-radius:999px;font-size:13px;font-weight:600;background:var(--ph-primary);color:#fff;';
    var hover = 'onmouseover="this.style.background=\'#111\';this.style.color=\'#fff\';this.style.borderColor=\'#111\'" onmouseout="this.style.background=\'\';this.style.color=\'var(--ph-text)\';this.style.borderColor=\'var(--ph-border)\'"';

    var html = '<nav aria-label="Products pagination" id="pagination-section"><ul style="display:flex;gap:6px;justify-content:center;list-style:none;padding:0;margin:0;">';

    if (current > 1) {
        html += '<li><a class="pagination-link" href="#" data-page="1" style="' + s + hover + '" aria-label="First">&laquo;&laquo;</a></li>';
        html += '<li><a class="pagination-link" href="#" data-page="' + (current - 1) + '" style="' + s + hover + '" aria-label="Previous">&laquo;</a></li>';
    }

    for (var i = 1; i <= total; i++) {
        if (i === current) {
            html += '<li><span style="' + active + '">' + i + '</span></li>';
        } else if (i > current - 3 && i < current + 3) {
            html += '<li><a class="pagination-link" href="#" data-page="' + i + '" style="' + s + hover + '">' + i + '</a></li>';
        }
    }

    if (current < total) {
        html += '<li><a class="pagination-link" href="#" data-page="' + (current + 1) + '" style="' + s + hover + '" aria-label="Next">&raquo;</a></li>';
        html += '<li><a class="pagination-link" href="#" data-page="' + total + '" style="' + s + hover + '" aria-label="Last">&raquo;&raquo;</a></li>';
    }

    html += '</ul></nav>';
    section.replaceWith(html);
}

function showToast(message, type) {
    if (typeof bootstrap === 'undefined') return;
    const colors = {success: 'success', error: 'danger', warning: 'warning', info: 'info'};
    const icons = {success: 'fa-check-circle', error: 'fa-exclamation-circle', warning: 'fa-exclamation-triangle', info: 'fa-info-circle'};
    const color = colors[type] || 'info';
    const icon = icons[type] || 'fa-info-circle';
    const toast = $(
        '<div class="toast align-items-center text-white bg-' + color + ' border-0" role="alert">' +
        '<div class="d-flex"><div class="toast-body"><i class="fas ' + icon + ' me-2"></i>' + message + '</div>' +
        '<button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast"></button></div></div>'
    );
    $('#toast-container').append(toast);
    const bsToast = new bootstrap.Toast(toast[0]);
    bsToast.show();
    toast.on('hidden.bs.toast', function() { $(this).remove(); });
}

function formatCurrency(amount) {
    return new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' }).format(amount);
}

function debounce(func, wait) {
    let timeout;
    return function executedFunction(...args) {
        const later = () => { clearTimeout(timeout); func(...args); };
        clearTimeout(timeout);
        timeout = setTimeout(later, wait);
    };
}

window.WatchStore = { showToast, formatCurrency, debounce };
