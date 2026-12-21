/* ═══════════════════════════════════════════════════════════════════════════
   API Key Management — admin panel JavaScript
   Vanilla JS + Bootstrap 5, matching the existing admin dashboard stack.
   SECURITY: raw credentials are fetched on demand only and never stored in
   localStorage/sessionStorage or written into the DOM except transiently.
   ═══════════════════════════════════════════════════════════════════════════ */

(function () {
  'use strict';

  const csrfToken = (document.querySelector('meta[name="csrf-token"]') || {}).content || '';
  const isListPage = !!document.getElementById('apiKeyForm');
  const isDetailPage = !!document.getElementById('apiKeyEditForm');

  function readJson(id) {
    const node = document.getElementById(id);
    if (!node) return null;
    try { return JSON.parse(node.textContent); } catch (e) { return null; }
  }

  async function request(url, options) {
    const opts = options || {};
    const method = (opts.method || 'GET').toUpperCase();
    const headers = Object.assign({}, opts.headers || {});
    if (method !== 'GET' && method !== 'HEAD') {
      headers['X-CSRFToken'] = csrfToken;
    }
    if (opts.body && typeof opts.body === 'object' && !(opts.body instanceof FormData)) {
      headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(opts.body);
    }
    const response = await fetch(url, Object.assign({ credentials: 'same-origin' }, opts, { method, headers }));
    let data = {};
    try { data = await response.json(); } catch (e) { data = {}; }
    if (!response.ok) {
      const error = new Error(data.detail || data.message || `Request failed (${response.status}).`);
      error.payload = data;
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function ensureToastStack() {
    let stack = document.querySelector('.apikey-toast-stack');
    if (!stack) {
      stack = document.createElement('div');
      stack.className = 'apikey-toast-stack';
      document.body.appendChild(stack);
    }
    return stack;
  }

  function toast(message, type) {
    const kinds = { success: 'bg-success', error: 'bg-danger', warning: 'bg-warning', info: 'bg-info' };
    const el = document.createElement('div');
    el.className = `toast align-items-center text-white ${kinds[type] || kinds.info} border-0`;
    el.setAttribute('role', 'status');
    el.innerHTML = '<div class="d-flex"><div class="toast-body"></div>' +
      '<button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast"></button></div>';
    el.querySelector('.toast-body').textContent = message;
    ensureToastStack().appendChild(el);
    const instance = new bootstrap.Toast(el, { delay: 4500 });
    el.addEventListener('hidden.bs.toast', () => el.remove());
    instance.show();
  }

  function flashOnReload(message, type) {
    try {
      sessionStorage.setItem('apikeyToast', JSON.stringify({ message, type: type || 'success' }));
    } catch (e) { /* storage may be blocked; ignore */ }
    window.location.reload();
  }

  function showErrors(form, errors) {
    form.querySelectorAll('.field-error').forEach((el) => { el.textContent = ''; });
    if (!errors) return;
    Object.keys(errors).forEach((field) => {
      const target = form.querySelector(`[data-error-for="${field}"]`);
      if (target) target.textContent = Array.isArray(errors[field]) ? errors[field].join(' ') : errors[field];
    });
  }

  function formValues(form) {
    const data = {};
    new FormData(form).forEach((value, key) => { data[key] = value; });
    ['is_active', 'env_sync_enabled'].forEach((flag) => {
      const input = form.elements[flag];
      if (!input) return;
      if (input.type === 'checkbox') {
        data[flag] = !!input.checked;
      } else {
        data[flag] = ['true', '1', 'on', 'active'].indexOf(String(input.value).toLowerCase()) !== -1;
      }
    });
    return data;
  }

  document.addEventListener('DOMContentLoaded', function () {
    const pending = (() => {
      try { return JSON.parse(sessionStorage.getItem('apikeyToast') || 'null'); } catch (e) { return null; }
    })();
    if (pending) {
      sessionStorage.removeItem('apikeyToast');
      toast(pending.message, pending.type);
    }

    // ── LIST PAGE ────────────────────────────────────────────────────────
    if (isListPage) {
      const form = document.getElementById('apiKeyForm');
      const drawerTitle = document.getElementById('apiKeyDrawerTitle');
      const submitLabel = document.getElementById('apiKeySubmitLabel');
      const configs = readJson('apiKeyConfigs') || [];
      let editingId = null;

      function fillForm(config) {
        ['name', 'provider', 'api_url', 'environment', 'description',
         'env_api_key', 'env_api_secret', 'env_api_url', 'env_client_id', 'env_client_secret'].forEach((field) => {
          const input = form.elements[field];
          if (input) input.value = config[field] == null ? '' : config[field];
        });
        ['api_key', 'api_secret', 'client_id', 'client_secret'].forEach((field) => {
          const input = form.elements[field];
          if (input) input.value = '';
          const hint = form.querySelector(`[data-hint-for="${field}"]`);
          if (hint) {
            const info = (config.secrets && config.secrets[field]) || {};
            hint.textContent = info.configured ? `Saved: ${info.masked} — leave blank to keep it.` : 'Not configured.';
          }
        });
        form.elements.is_active.checked = !!config.is_active;
        form.elements.env_sync_enabled.checked = config.env_sync_enabled !== false;
      }

      function resetForm() {
        form.reset();
        editingId = null;
        showErrors(form, {});
        form.querySelectorAll('[data-hint-for]').forEach((el) => { el.textContent = 'Not configured.'; });
        if (drawerTitle) drawerTitle.textContent = 'Add New API Key';
        if (submitLabel) submitLabel.textContent = 'Save API Key';
      }

      document.querySelectorAll('[data-add-apikey]').forEach((btn) => {
        btn.addEventListener('click', resetForm);
      });

      document.querySelectorAll('[data-edit-apikey]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const id = Number(btn.getAttribute('data-edit-apikey'));
          const config = configs.find((item) => item.id === id);
          if (!config) return;
          resetForm();
          editingId = id;
          fillForm(config);
          if (drawerTitle) drawerTitle.textContent = `Edit ${config.name}`;
          if (submitLabel) submitLabel.textContent = 'Save Changes';
        });
      });

      form.addEventListener('submit', async function (event) {
        event.preventDefault();
        const values = formValues(form);
        const submit = form.querySelector('[type="submit"]');
        if (submit) submit.disabled = true;
        showErrors(form, {});
        try {
          const url = editingId
            ? `/api/v1/admin/api-keys/${editingId}/`
            : '/api/v1/admin/api-keys/';
          const result = await request(url, {
            method: editingId ? 'PATCH' : 'POST',
            body: values,
          });
          flashOnReload(result.message + (result.warning ? ' ' + result.warning : ''), result.warning ? 'warning' : 'success');
        } catch (error) {
          showErrors(form, error.payload && error.payload.errors);
          toast(error.message, 'error');
        } finally {
          if (submit) submit.disabled = false;
        }
      });

      const deleteModal = document.getElementById('apiKeyDeleteModal');
      if (deleteModal) {
        deleteModal.addEventListener('show.bs.modal', function (event) {
          const btn = event.relatedTarget;
          const id = btn && btn.getAttribute('data-delete-apikey');
          const name = btn && btn.getAttribute('data-delete-name');
          const idField = document.getElementById('apiKeyDeleteId');
          const nameField = document.getElementById('apiKeyDeleteName');
          if (idField) idField.value = id || '';
          if (nameField) nameField.textContent = name || '';
        });
        const confirmBtn = document.getElementById('apiKeyDeleteConfirm');
        if (confirmBtn) {
          confirmBtn.addEventListener('click', async function () {
            const id = (document.getElementById('apiKeyDeleteId') || {}).value;
            if (!id) return;
            const purge = !!(document.getElementById('apiKeyPurgeEnv') || {}).checked;
            confirmBtn.disabled = true;
            try {
              const result = await request(`/api/v1/admin/api-keys/${id}/?purge_env=${purge ? 'true' : 'false'}`, {
                method: 'DELETE',
              });
              flashOnReload(result.message, result.warning ? 'warning' : 'success');
            } catch (error) {
              toast(error.message, 'error');
              confirmBtn.disabled = false;
            }
          });
        }
      }

      const importBtn = document.getElementById('apiKeyImportEnv');
      if (importBtn) {
        importBtn.addEventListener('click', async function () {
          importBtn.disabled = true;
          try {
            const result = await request('/api/v1/admin/api-keys/import-env/', { method: 'POST' });
            flashOnReload(result.message, 'success');
          } catch (error) {
            toast(error.message, 'error');
            importBtn.disabled = false;
          }
        });
      }

      const search = document.getElementById('apiKeySearch');
      if (search) {
        search.addEventListener('input', function () {
          const term = search.value.trim().toLowerCase();
          document.querySelectorAll('[data-apikey-row]').forEach((row) => {
            row.hidden = !!term && row.textContent.toLowerCase().indexOf(term) === -1;
          });
        });
      }
    }

    // ── DETAIL PAGE ──────────────────────────────────────────────────────
    if (isDetailPage) {
      const config = readJson('apiKeyData') || {};
      const canReveal = !!config.can_reveal;
      const revealed = {};

      async function reveal(field, purpose) {
        if (!canReveal) {
          toast('Your account is not authorized to view API credentials.', 'error');
          return null;
        }
        const result = await request(`/api/v1/admin/api-keys/${config.id}/reveal/`, {
          method: 'POST',
          body: { field, purpose },
        });
        return result.value || '';
      }

      document.querySelectorAll('[data-reveal]').forEach((btn) => {
        btn.addEventListener('click', async function () {
          const field = btn.getAttribute('data-reveal');
          const valueNode = document.querySelector(`[data-secret-value="${field}"]`);
          if (!valueNode) return;
          if (revealed[field] !== undefined) {
            valueNode.textContent = ((config.secrets || {})[field] || {}).masked || '';
            delete revealed[field];
            btn.setAttribute('data-bs-title', 'Show');
            btn.innerHTML = '<i class="fas fa-eye"></i>';
            return;
          }
          btn.disabled = true;
          try {
            const value = await reveal(field, 'view');
            if (value === null) return;
            revealed[field] = value;
            valueNode.textContent = value || '(not configured)';
            btn.setAttribute('data-bs-title', 'Hide');
            btn.innerHTML = '<i class="fas fa-eye-slash"></i>';
          } catch (error) {
            toast(error.message, 'error');
          } finally {
            btn.disabled = false;
          }
        });
      });

      document.querySelectorAll('[data-copy]').forEach((btn) => {
        btn.addEventListener('click', async function () {
          const field = btn.getAttribute('data-copy');
          btn.disabled = true;
          try {
            let value = revealed[field];
            if (value === undefined) {
              value = await reveal(field, 'copy');
              if (value === null) return;
            }
            if (!value) { toast('No credential is configured for this field.', 'warning'); return; }
            if (!navigator.clipboard || !navigator.clipboard.writeText) {
              toast('Clipboard access is unavailable in this browser.', 'error');
              return;
            }
            await navigator.clipboard.writeText(value);
            toast('Copied to clipboard. Clear your clipboard after use.', 'success');
          } catch (error) {
            toast(error.message, 'error');
          } finally {
            btn.disabled = false;
          }
        });
      });

      const editForm = document.getElementById('apiKeyEditForm');
      editForm.addEventListener('submit', async function (event) {
        event.preventDefault();
        const submit = editForm.querySelector('[type="submit"]');
        if (submit) submit.disabled = true;
        showErrors(editForm, {});
        try {
          const result = await request(`/api/v1/admin/api-keys/${config.id}/`, {
            method: 'PATCH',
            body: formValues(editForm),
          });
          flashOnReload(result.message + (result.warning ? ' ' + result.warning : ''), result.warning ? 'warning' : 'success');
        } catch (error) {
          showErrors(editForm, error.payload && error.payload.errors);
          toast(error.message, 'error');
        } finally {
          if (submit) submit.disabled = false;
        }
      });

      const statusBtn = document.getElementById('apiKeyStatusToggle');
      if (statusBtn) {
        statusBtn.addEventListener('click', async function () {
          statusBtn.disabled = true;
          try {
            const next = !config.is_active;
            const result = await request(`/api/v1/admin/api-keys/${config.id}/status/`, {
              method: 'PATCH',
              body: { is_active: next },
            });
            flashOnReload(result.message, 'success');
          } catch (error) {
            toast(error.message, 'error');
            statusBtn.disabled = false;
          }
        });
      }

      const testBtn = document.getElementById('apiKeyTestBtn');
      if (testBtn) {
        testBtn.addEventListener('click', async function () {
          const panel = document.getElementById('apiKeyTestResult');
          const text = document.getElementById('apiKeyTestMessage');
          testBtn.disabled = true;
          if (panel) { panel.className = 'apikey-test-result show'; panel.classList.remove('ok', 'bad'); }
          if (text) text.textContent = 'Testing connection…';
          try {
            const result = await request(`/api/v1/admin/api-keys/${config.id}/test/`, { method: 'POST' });
            if (panel) panel.classList.add(result.success ? 'ok' : 'bad');
            if (text) {
              const status = result.http_status ? ` (HTTP ${result.http_status})` : '';
              text.textContent = `${result.message}: ${result.detail_message}${status}`;
            }
          } catch (error) {
            if (panel) panel.classList.add('bad');
            if (text) text.textContent = error.message;
          } finally {
            testBtn.disabled = false;
          }
        });
      }

      const deleteModal = document.getElementById('apiKeyDeleteModal');
      if (deleteModal) {
        const confirmBtn = document.getElementById('apiKeyDeleteConfirm');
        if (confirmBtn) {
          confirmBtn.addEventListener('click', async function () {
            const purge = !!(document.getElementById('apiKeyPurgeEnv') || {}).checked;
            confirmBtn.disabled = true;
            try {
              const result = await request(`/api/v1/admin/api-keys/${config.id}/?purge_env=${purge ? 'true' : 'false'}`, {
                method: 'DELETE',
              });
              sessionStorage.setItem('apikeyToast', JSON.stringify({ message: 'Redirecting to API Keys Management…', type: 'info' }));
              window.location.href = '/dashboard/settings/api-keys/';
            } catch (error) {
              toast(error.message, 'error');
              confirmBtn.disabled = false;
            }
          });
        }
      }
    }
  });
})();
