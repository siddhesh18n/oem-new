/* Integration detail: credentials, reveal/copy, test, status and deletion. */
(function () {
  'use strict';

  var root = document.getElementById('integrationDetail');
  if (!root) { return; }
  var integrationId = root.dataset.integrationId;
  var csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || '';
  var API_BASE = '/api/admin/integrations/' + integrationId + '/';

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
          var errors = data.errors || {};
          var first = Object.keys(errors)[0];
          var message = first ? errors[first] : (data.message || data.detail || 'Request failed (' + response.status + ').');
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

  function reload(delay) { setTimeout(function () { window.location.reload(); }, delay || 500); }

  // Save credentials
  var configForm = document.getElementById('integrationConfigForm');
  if (configForm) {
    configForm.addEventListener('submit', function (event) {
      event.preventDefault();
      var values = {};
      configForm.querySelectorAll('[data-field-key]').forEach(function (row) {
        var control = row.querySelector('input[name], select[name]');
        if (!control) { return; }
        var value = String(control.value || '').trim();
        if (value) { values[control.name] = value; }
      });
      var button = document.getElementById('saveConfigBtn');
      button.disabled = true;
      request(API_BASE + 'credentials/', {
        method: 'POST',
        body: JSON.stringify({ values: values, sync_env: true })
      }).then(function (data) {
        toast(data.message || 'Saved.', 'success');
        if (data.warning) { toast(data.warning, 'error'); }
        configForm.querySelectorAll('input.secret-input').forEach(function (input) { input.value = ''; });
        reload();
      }).catch(function (error) {
        toast(error.message, 'error');
        button.disabled = false;
      });
    });
  }

  // Reveal / copy credentials. Raw values stay in memory only until reload.
  var revealed = {};
  document.querySelectorAll('.reveal-btn').forEach(function (button) {
    button.addEventListener('click', function () {
      var key = button.dataset.field;
      var purpose = button.dataset.purpose;
      request(API_BASE + 'credentials/reveal/', {
        method: 'POST',
        body: JSON.stringify({ configuration_key: key, purpose: purpose })
      }).then(function (data) {
        var input = document.getElementById('field-' + key);
        if (purpose === 'copy') {
          if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(data.value)
              .then(function () { toast('Credential copied to clipboard.', 'success'); })
              .catch(function () { toast('Copy was blocked by the browser.', 'error'); });
          } else {
            toast('Clipboard access is unavailable in this browser.', 'error');
          }
          return;
        }
        revealed[key] = data.value;
        if (input) {
          var showing = input.type === 'text';
          input.type = showing ? 'password' : 'text';
          input.value = showing ? '' : data.value;
          button.innerHTML = showing ? '<i class="fas fa-eye"></i>' : '<i class="fas fa-eye-slash"></i>';
        }
      }).catch(function (error) { toast(error.message, 'error'); });
    });
  });

  // Test connection
  ['testConnectionBtn', 'testConnectionBtnSide'].forEach(function (id) {
    var button = document.getElementById(id);
    if (!button) { return; }
    button.addEventListener('click', function () {
      button.disabled = true;
      var original = button.innerHTML;
      button.innerHTML = '<i class="fas fa-spinner fa-spin me-1"></i> Testing...';
      request(API_BASE + 'test-connection/', { method: 'POST', body: '{}' })
        .then(function (data) {
          toast(data.message + ' — ' + data.detail_message, data.success ? 'success' : 'error');
          reload(900);
        })
        .catch(function (error) {
          toast(error.message, 'error');
          button.disabled = false;
          button.innerHTML = original;
        });
    });
  });

  // Activate / deactivate
  var statusButton = document.getElementById('toggleStatusBtn');
  if (statusButton) {
    statusButton.addEventListener('click', function () {
      var next = statusButton.dataset.current === 'active' ? 'inactive' : 'active';
      statusButton.disabled = true;
      request(API_BASE + 'status/', { method: 'PATCH', body: JSON.stringify({ status: next }) })
        .then(function (data) { toast(data.message, 'success'); reload(); })
        .catch(function (error) { toast(error.message, 'error'); statusButton.disabled = false; });
    });
  }

  // Edit metadata
  var editForm = document.getElementById('editIntegrationForm');
  if (editForm) {
    editForm.addEventListener('submit', function (event) {
      event.preventDefault();
      var data = new FormData(editForm);
      var payload = {};
      ['name', 'provider', 'description', 'api_endpoint', 'environment', 'status'].forEach(function (key) {
        payload[key] = data.get(key);
      });
      request(API_BASE, { method: 'PUT', body: JSON.stringify(payload) })
        .then(function (result) { toast(result.message, 'success'); reload(); })
        .catch(function (error) { toast(error.message, 'error'); });
    });
  }

  // Delete selected credentials
  var deleteForm = document.getElementById('deleteCredentialsForm');
  if (deleteForm) {
    deleteForm.addEventListener('submit', function (event) {
      event.preventDefault();
      var keys = Array.prototype.map.call(
        deleteForm.querySelectorAll('input[name="delete_key"]:checked'),
        function (input) { return input.value; }
      );
      if (!keys.length) { toast('Select at least one credential.', 'error'); return; }
      request(API_BASE + 'credentials/', {
        method: 'DELETE',
        body: JSON.stringify({
          keys: keys,
          purge_env: deleteForm.querySelector('input[name="purge_env"]').checked
        })
      }).then(function (data) { toast(data.message, 'success'); reload(); })
        .catch(function (error) { toast(error.message, 'error'); });
    });
  }

  // Delete integration
  var deleteButton = document.getElementById('confirmDeleteIntegration');
  if (deleteButton) {
    deleteButton.addEventListener('click', function () {
      deleteButton.disabled = true;
      request(API_BASE, { method: 'DELETE' })
        .then(function (data) {
          toast(data.message, 'success');
          var listLink = document.querySelector('.integration-breadcrumb a');
          setTimeout(function () {
            window.location.href = listLink ? listLink.href : '/dashboard/settings/integrations/';
          }, 500);
        })
        .catch(function (error) { toast(error.message, 'error'); deleteButton.disabled = false; });
    });
  }
})();
