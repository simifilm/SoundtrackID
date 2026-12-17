// Starts the page, once every other script has run. Loaded last.

// No browser menu on right-click (Save as, Save video as, …), except in text
// fields, where it holds Copy and Paste, and on selected text, for Copy.
document.addEventListener('contextmenu', e => {
  if (!e.target.closest('input[type="text"], input[type="password"]') && !onSelectedText(e)) e.preventDefault();
});

// By where the click is, as its element may reach beyond the selection. The
// player and pictures can be in one too, e.g. after Select All.
function onSelectedText(e) {
  const selection = getSelection();
  if (selection.isCollapsed || e.target.closest('video, canvas, img')) return false;
  return [...selection.getRangeAt(0).getClientRects()].some(r =>
    e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom);
}

// Back on the page while the server analyzes a film or resumes a run, or
// either for a batch (e.g. the page reloaded): show it again, where it is.
async function followJobUnderWay() {
  const jobs = await fetch('/jobs').then(r => r.ok ? r.json() : []).catch(() => []);
  const job = jobs[jobs.length - 1];   // the latest
  if (!job) return;
  if (job.kind === 'resume') {
    if (await openRun(job.name)) followResume(job.id);
  } else if (job.kind === 'batch' || job.kind === 'batch_resume') {
    followBatch(job);
  } else {
    showProgress();
    followAnalysis(job.id);
  }
}

// In the desktop app, tell of a newer release on GitHub (its latest that isn't a
// pre-release). Not in a development or test build, which all have the version
// in tauri.conf.json. Without an answer, e.g. offline, the page says nothing.
const updateAvailable = document.getElementById('update-available');

async function checkForUpdate() {
  if (!window.__TAURI__) return;
  try {
    const current = await window.__TAURI__.app.getVersion();
    if (current === '0.1.0') return;
    const r = await fetch('https://api.github.com/repos/simifilm/SoundtrackID/releases/latest');
    if (!r.ok) throw new Error('GitHub returned ' + r.status);
    const release = await r.json();
    const latest = release.tag_name.replace(/^v/, '');
    if (latest.localeCompare(current, undefined, { numeric: true }) <= 0) return;
    document.getElementById('ua-text').textContent = `SoundtrackID ${latest} is available. You have ${current}.`;
    // Not a link to a new window: the app opens the pages it is sent to in the
    // system browser (on_navigation in main.rs), but ignores new windows on Windows.
    document.getElementById('ua-open').onclick = () => {
      updateAvailable.close();
      location.href = release.html_url;
    };
    updateAvailable.showModal();
  } catch (err) {
    console.warn('Could not check for an update:', err);
  }
}
document.getElementById('ua-later').addEventListener('click', () => updateAvailable.close());

checkForUpdate();
loadApiKeyState();
// Then a job under way, whose progress hides the recent runs again.
loadHistory().then(followJobUnderWay);
