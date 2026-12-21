/* Integrations listing: search, add-integration drawer and .env detection. */
(function () {
  'use strict';

  var csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || '';
  var API_BASE = '/api/admin/integrations/';

  function request(url, options) {
    options = options || {};
    options.credentials = 'same-origin';
    options.headers = Object.assign({
      'Content-Type': 'application/json',
      'X-CSRFToken': csrfToken,
      'Accept': 'application/json'
    }, options.headers || {});
    return fetch(url, options).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (data) {
        if (!response.ok) {
          var message = data.message || data.detail || 'Request failed (' + response.status + ').';
          throw new Error(message);
        }
        return data;
      });
    });
  }

  function toast(message, kind) {
    var wrap = document.getElementById('integrationToastWrap');
    if (!wrap) { window.alert(message); return; }
    var el = document.createElement('div');
    el.className = 'integration-toast ' + (kind || 'info');
    el.textContent = message;
    wrap.appendChild(el);
    setTimeout(function () { el.remove(); }, 4500);
  }

  // Search
  var search = document.getElementById('integrationSearch');
  if (search) {
    search.addEventListener('input', function () {
      var term = search.value.trim().toLowerCase();
      var visible = 0;
      document.querySelectorAll('[data-integration-card]').forEach(function (card) {
        var match = (card.dataset.search || '').indexOf(term) !== -1;
        card.style.display = match ? '' : 'none';
        if (match) { visible += 1; }
      });
      document.querySelectorAll('[data-integration-section]').forEach(function (section) {
        var any = Array.prototype.some.call(
          section.querySelectorAll('[data-integration-card]'),
          function (card) { return card.style.display !== 'none'; }
        );
        section.style.display = any ? '' : 'none';
      });
      var noResults = document.getElementById('integrationNoResults');
      if (noResults) { noResults.hidden = visible !== 0; }
    });
  }

  // Dynamic configuration field rows
  var rowsHost = document.getElementById('configFieldRows');
  var addFieldBtn = document.getElementById('addConfigFieldBtn');

  function addFieldRow(values) {
    if (!rowsHost) { return; }
    values = values || {};
    var row = document.createElement('div');
    row.className = 'integration-field-row';
    row.innerHTML = '' +
      '<div class="row g-2">' +
        '<div class="col-md-3"><label class="form-label">Key</label><input class="form-control form-control-sm" data-cf="key" placeholder="api_key" value="' + (values.key || '') + '"></div>' +
        '<div class="col-md-3"><label class="form-label">Label</label><input class="form-control form-control-sm" data-cf="label" placeholder="API Key" value="' + (values.label || '') + '"></div>' +
        '<div class="col-md-3"><label class="form-label">Type</label><select class="form-select form-select-sm" data-cf="type">' +
          '<option value="text">Text</option><option value="password">Password</option><option value="email">Email</option>' +
          '<option value="url">URL</option><option value="number">Number</option><option value="select">Select</option>' +
        '</select></div>' +
        '<div class="col-md-3"><label class="form-label">Env variable</label><input class="form-control form-control-sm" data-cf="env" placeholder="MY_API_KEY" value="' + (values.env || '') + '"></div>' +
        '<div class="col-md-6"><label class="form-label">Help text</label><input class="form-control form-control-sm" data-cf="help" value="' + (values.help || '') + '"></div>' +
        '<div class="col-md-3"><label class="form-check-label small d-block">&nbsp;</label><div class="form-check"><input class="form-check-input" type="checkbox" data-cf="required" ' + (values.required ? 'checked' : '') + '><label class="form-check-label small">Required</label></div></div>' +
        '<div class="col-md-3"><label class="form-check-label small d-block">&nbsp;</label><div class="form-check"><input class="form-check-input" type="checkbox" data-cf="secret" ' + (values.secret !== false ? 'checked' : '') + '><label class="form-check-label small">Secret</label></div></div>' +
      '</div>' +
      '<button type="button" class="btn btn-sm btn-link text-danger p-0 mt-1 remove-field">Remove</button>';
    row.querySelector('[data-cf="type"]').value = values.type || 'password';
    row.querySelector('.remove-field').addEventListener('click', function () { row.remove(); });
    rowsHost.appendChild(row);
  }

  if (addFieldBtn) {
    addFieldBtn.addEventListener('click', function () { addFieldRow(); });
    addFieldRow({ key: 'api_key', label: 'API Key', type: 'password', required: true, secret: true });
  }

  var addForm = document.getElementById('addIntegrationForm');
  if (addForm) {
    addForm.addEventListener('submit', function (event) {
      event.preventDefault();
      var formData = new FormData(addForm);
      var fieldsConfig = Array.prototype.map.call(
        rowsHost ? rowsHost.querySelectorAll('.integration-field-row') : [],
        function (row) {
          function val(name) { return row.querySelector('[data-cf="' + name + '"]').value.trim(); }
          function checked(name) { return row.querySelector('[data-cf="' + name + '"]').checked; }
          return {
            key: val('key'), label: val('label'), type: val('type'), env: val('env'),
            help: val('help'), required: checked('required'), secret: checked('secret')
          };
        }
      ).filter(function (item) { return item.key && item.label; });

      var payload = {
        name: formData.get('name'), provider: formData.get('provider'),
        category: formData.get('category'), logo: formData.get('logo'),
        logo_text: formData.get('logo_text'), description: formData.get('description'),
        api_endpoint: formData.get('api_endpoint'), environment: formData.get('environment'),
        status: formData.get('status'), fields_config: fieldsConfig
      };
      var submit = addForm.querySelector('[type="submit"]');
      submit.disabled = true;
      request(API_BASE, { method: 'POST', body: JSON.stringify(payload) })
        .then(function (data) {
          toast(data.message || 'Integration added.', 'success');
          setTimeout(function () { window.location.reload(); }, 400);
        })
        .catch(function (error) { toast(error.message, 'error'); submit.disabled = false; });
    });
  }

  // .env detection
  var detectBtn = document.getElementById('detectEnvBtn');
  var detectModalEl = document.getElementById('envDetectModal');
  if (detectBtn && detectModalEl) {
    var detectModal = bootstrap.Modal.getOrCreateInstance(detectModalEl);
    detectBtn.addEventListener('click', function () {
      request(API_BASE + 'env/')
        .then(function (data) {
          var host = document.getElementById('envDetectBody');
          var found = 0;
          var html = '<div class="list-group list-group-flush small">';
          Object.keys(data.integrations || {}).forEach(function (slug) {
            var item = data.integrations[slug];
            if (item.detected) {
              found += 1;
              var vars = Object.keys(item.variables).filter(function (name) { return item.variables[name].configured; });
              html += '<div class="list-group-item px-0"><strong>' + item.name + '</strong><br><span class="text-muted">' +
                vars.map(function (v) { return v + ': ' + (item.variables[v].preview || 'set'); }).join(' · ') + '</span></div>';
            }
          });
          html += '</div>';
          host.innerHTML = found ? html : '<p class="text-muted mb-0">No known credentials were found in .env.</p>';
          detectModal.show();
        })
        .catch(function (error) { toast(error.message, 'error'); });
    });

    var importBtn = document.getElementById('importEnvBtn');
    if (importBtn) {
      importBtn.addEventListener('click', function () {
        importBtn.disabled = true;
        request(API_BASE + 'import-env/', { method: 'POST', body: '{}' })
          .then(function (data) {
            toast(data.message, 'success');
            setTimeout(function () { window.location.reload(); }, 400);
          })
          .catch(function (error) { toast(error.message, 'error'); importBtn.disabled = false; });
      });
    }
  }

  window.integrationToast = toast;
})();
