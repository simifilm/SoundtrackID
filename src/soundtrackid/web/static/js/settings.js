// The analysis settings and the API keys the providers need.

// Settings wiring
document.getElementById('opt-threshold').addEventListener('input', function() {
  document.getElementById('opt-threshold-val').textContent = this.value + '%';
});

// ── Music classes ─────────────────────────────────────────────────────────
// The classifier's classes whose probabilities, added up, make a window's music
// score. Kept by the page only, not saved: a reload starts from the default
// (the server's too, defaults.MUSIC_LABELS).
const DEFAULT_MUSIC_LABELS = ['Music'];
let musicLabels = [...DEFAULT_MUSIC_LABELS];
let classifierLabels = null;   // all the classifier's classes, once loaded
const musicClasses    = document.getElementById('music-classes');
const musicClassesBtn = document.getElementById('opt-music-classes');
const mcList   = document.getElementById('mc-list');
const mcFilter = document.getElementById('mc-filter');
const mcStatus = document.getElementById('mc-status');

// The ticked classes first, then the others, each in the classifier's order.
function renderMusicClasses() {
  const ticked = new Set(musicLabels);
  mcList.replaceChildren(...[
    ...classifierLabels.filter(l => ticked.has(l)),
    ...classifierLabels.filter(l => !ticked.has(l)),
  ].map(l => {
    const box = Object.assign(document.createElement('input'), { type: 'checkbox', value: l, checked: ticked.has(l) });
    const label = document.createElement('label');
    label.append(box, ' ' + l);
    const li = document.createElement('li');
    li.append(label);
    return li;
  }));
  filterMusicClasses();
}

function filterMusicClasses() {
  const text = mcFilter.value.trim().toLowerCase();
  mcList.querySelectorAll('li').forEach(li => {
    li.hidden = !li.textContent.toLowerCase().includes(text);
  });
}

function updateMusicClassesBtn() {
  musicClassesBtn.textContent = `Music classes (${musicLabels.length})`;
}

musicClassesBtn.addEventListener('click', async () => {
  mcFilter.value = '';
  mcStatus.textContent = '';
  musicClasses.showModal();
  if (!classifierLabels) {
    mcStatus.textContent = 'Loading the classes…';
    try {
      const r = await fetch('/classifier/labels');
      if (!r.ok) throw new Error('server returned ' + r.status);
      classifierLabels = (await r.json()).labels;
      mcStatus.textContent = '';
    } catch (err) {
      mcStatus.textContent = 'Could not load the classes: ' + err.message;
      return;
    }
  }
  renderMusicClasses();
});
mcList.addEventListener('change', () => {
  musicLabels = Array.from(mcList.querySelectorAll('input:checked'), cb => cb.value);
  updateMusicClassesBtn();
});
mcFilter.addEventListener('input', filterMusicClasses);
document.getElementById('mc-reset').addEventListener('click', () => {
  musicLabels = [...DEFAULT_MUSIC_LABELS];
  updateMusicClassesBtn();
  if (classifierLabels) renderMusicClasses();
});
document.getElementById('mc-close').addEventListener('click', () => musicClasses.close());

// ── API keys settings ─────────────────────────────────────────────────────
// Key fields each provider needs (Shazam needs none).
const PROVIDER_KEYS = {
  acrcloud: ['acrcloud_host', 'acrcloud_access_key', 'acrcloud_access_secret'],
  audd: ['audd_api_token'],
};
let apiKeyState = null;  // last /settings response

// Labels of providers with a missing key, e.g. ['ACRCloud'].
function providersMissingKeys(providers = selectedProviders()) {
  if (!apiKeyState) return [];
  return providers
    .filter(p => (PROVIDER_KEYS[p] || []).some(k => !apiKeyState[k]?.configured))
    .map(p => PROVIDER_LABELS[p]);
}

function updateProviderKeyWarning() {
  const missing = providersMissingKeys();
  const el = document.getElementById('provider-key-warning');
  el.hidden = missing.length === 0;
  el.textContent = `API keys missing for ${missing.join(' and ')}. Add them under API keys below.`;
}
// Keep the ticked providers for the next start; none ticked clears the choice.
function saveProviders() {
  fetch('/settings', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ providers: selectedProviders() }),
  }).catch(() => { /* offline is fine */ });
}
document.querySelectorAll('.opt-provider').forEach(cb =>
  cb.addEventListener('change', () => { updateProviderKeyWarning(); saveProviders(); }));

async function loadApiKeyState() {
  try {
    const r = await fetch('/settings');
    if (!r.ok) return;
    const state = await r.json();
    apiKeyState = state;
    // Tick the providers chosen last time; none saved keeps the page's default.
    if (state.providers.length) {
      document.querySelectorAll('.opt-provider').forEach(cb => {
        cb.checked = state.providers.includes(cb.value);
      });
    }
    document.querySelectorAll('#api-keys input[data-key]').forEach(inp => {
      const s = state[inp.dataset.key];
      inp.value = '';
      inp.placeholder = (s && s.configured) ? s.preview : 'not set';
    });
    updateProviderKeyWarning();
  } catch (_) { /* offline is fine */ }
}


document.getElementById('save-keys').addEventListener('click', async () => {
  const status = document.getElementById('keys-status');
  // Send only fields the user typed into; blank fields keep their saved value.
  const payload = {};
  document.querySelectorAll('#api-keys input[data-key]').forEach(inp => {
    if (inp.value.trim() !== '') payload[inp.dataset.key] = inp.value.trim();
  });
  if (Object.keys(payload).length === 0) { status.textContent = 'Nothing to save.'; return; }
  status.textContent = 'Saving...';
  try {
    const r = await fetch('/settings', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!r.ok) throw new Error('server returned ' + r.status);
    status.textContent = 'Saved. New analyses will use these keys.';
    await loadApiKeyState();
  } catch (err) {
    status.textContent = 'Could not save: ' + err.message;
  }
});
