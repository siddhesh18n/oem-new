/* ═══════════════════════════════════════════════════════════════════════════
   Admin Dashboard — JavaScript
   ═══════════════════════════════════════════════════════════════════════════ */

document.addEventListener('DOMContentLoaded', function() {

  // ── Sidebar Toggle ────────────────────────────────────────────────────

  const sidebar = document.getElementById('adminSidebar');
  const overlay = document.getElementById('sidebarOverlay');
  const toggleBtn = document.getElementById('toggleSidebar');

  function toggleSidebar() {
    sidebar.classList.toggle('show');
    overlay.classList.toggle('show');
    document.body.style.overflow = sidebar.classList.contains('show') ? 'hidden' : '';
  }

  if (toggleBtn) {
    toggleBtn.addEventListener('click', toggleSidebar);
  }
  if (overlay) {
    overlay.addEventListener('click', toggleSidebar);
  }

  // ── Sidebar Sub-nav Toggle ────────────────────────────────────────────

  document.querySelectorAll('.nav-item.has-sub').forEach(function(item) {
    item.addEventListener('click', function(e) {
      e.preventDefault();
      var sub = this.nextElementSibling;
      var arrow = this.querySelector('.arrow');
      if (sub) {
        sub.classList.toggle('open');
        if (arrow) arrow.classList.toggle('open');
      }
    });
  });

  // Open current section's sub-nav on page load
  var activeItem = document.querySelector('.nav-item.active');
  if (activeItem) {
    var sub = activeItem.closest('.sub-nav');
    if (sub) {
      sub.classList.add('open');
      var parentArrow = sub.previousElementSibling.querySelector('.arrow');
      if (parentArrow) parentArrow.classList.add('open');
    }
  }

  // ── Auto-dismiss Messages ─────────────────────────────────────────────

  document.querySelectorAll('.alert-dismissible').forEach(function(alert) {
    setTimeout(function() {
      var bsAlert = new bootstrap.Alert(alert);
      bsAlert.close();
    }, 4000);
  });

  // ── Confirm Actions ───────────────────────────────────────────────────

  document.querySelectorAll('[data-confirm]').forEach(function(el) {
    el.addEventListener('click', function(e) {
      if (!confirm(this.getAttribute('data-confirm'))) {
        e.preventDefault();
      }
    });
  });

  // ── Product Form: Select All Colors / Sizes ───────────────────────────

  var selectAllColors = document.getElementById('selectAllColors');
  if (selectAllColors) {
    selectAllColors.addEventListener('change', function() {
      document.querySelectorAll('.color-checkbox').forEach(function(cb) {
        cb.checked = selectAllColors.checked;
      });
    });
  }

  var selectAllSizes = document.getElementById('selectAllSizes');
  if (selectAllSizes) {
    selectAllSizes.addEventListener('change', function() {
      document.querySelectorAll('.size-checkbox').forEach(function(cb) {
        cb.checked = selectAllSizes.checked;
      });
    });
  }

  // ── Image Preview ─────────────────────────────────────────────────────

  document.querySelectorAll('input[type="file"][data-preview]').forEach(function(input) {
    input.addEventListener('change', function() {
      var previewId = this.getAttribute('data-preview');
      var preview = document.getElementById(previewId);
      if (preview && this.files && this.files.length > 0) {
        preview.innerHTML = '';
        for (var i = 0; i < this.files.length && i < 6; i++) {
          var reader = new FileReader();
          reader.onload = function(e) {
            var img = document.createElement('img');
            img.src = e.target.result;
            img.className = 'product-thumb';
            img.style.marginRight = '4px';
            preview.appendChild(img);
          };
          reader.readAsDataURL(this.files[i]);
        }
      }
    });
  });

  // ── Barcode Search: Submit on Enter ───────────────────────────────────

  var barcodeInput = document.getElementById('barcodeInput');
  if (barcodeInput) {
    barcodeInput.addEventListener('keypress', function(e) {
      if (e.key === 'Enter') {
        e.preventDefault();
        this.closest('form').submit();
      }
    });
  }

  // ── Chart.js (if available) ───────────────────────────────────────────

  if (typeof Chart !== 'undefined') {
    // Monthly Revenue Chart
    var revenueCanvas = document.getElementById('revenueChart');
    if (revenueCanvas) {
      var months = JSON.parse(revenueCanvas.getAttribute('data-months') || '[]');
      var totals = JSON.parse(revenueCanvas.getAttribute('data-totals') || '[]');
      new Chart(revenueCanvas, {
        type: 'bar',
        data: {
          labels: months,
          datasets: [{
            label: 'Revenue',
            data: totals,
            backgroundColor: 'rgba(212, 175, 55, 0.6)',
            borderColor: '#d4af37',
            borderWidth: 2,
            borderRadius: 6,
          }]
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: { legend: { display: false } },
          scales: {
            y: { beginAtZero: true, grid: { color: 'rgba(0,0,0,0.05)' } },
            x: { grid: { display: false } }
          }
        }
      });
    }

    // Orders by Status (Doughnut)
    var statusCanvas = document.getElementById('statusChart');
    if (statusCanvas) {
      var labels = JSON.parse(statusCanvas.getAttribute('data-labels') || '[]');
      var counts = JSON.parse(statusCanvas.getAttribute('data-counts') || '[]');
      var colors = JSON.parse(statusCanvas.getAttribute('data-colors') || '[]');
      new Chart(statusCanvas, {
        type: 'doughnut',
        data: {
          labels: labels,
          datasets: [{
            data: counts,
            backgroundColor: colors,
            borderWidth: 0,
          }]
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: { legend: { position: 'bottom', labels: { padding: 16, font: { size: 11 } } } },
          cutout: '65%',
        }
      });
    }
  }

});
