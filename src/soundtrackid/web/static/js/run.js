// Showing a run's results; resuming, re-running and leaving it; looking up
// again the composers whose lookup failed.

function showResults(results) {
  if (!results) {
    errorArea.textContent = 'ERROR: server sent done event without results data';
    errorArea.style.display = 'block';
    return;
  }
  currentResults = results;
  resultsView.style.display = 'block';

  const cues = results.cues || [];
  const videoName = results.video_name;
  currentVideoName = videoName;

  setupVideo(results, videoName);
  renderFilmHeader(results.film);
  // A re-run and the VIAN export need the video the server stored for this run.
  document.getElementById('rerun-btn').style.display = results.video ? '' : 'none';
  document.getElementById('vian-export-btn').style.display = results.video ? '' : 'none';

  const tabs = document.getElementById('results-tabs');
  const tracksView = document.getElementById('tracks-view');
  const timelineView = document.getElementById('timeline-view');

  if (cues.length === 0) {
    tabs.style.display = 'none';
    tracksView.style.display = 'none';
    timelineView.style.display = 'none';
    document.getElementById('classes-view').style.display = 'none';
    emptyState.style.display = 'block';
  } else {
    emptyState.style.display = 'none';
    tabs.style.display = 'flex';
    renderTracks(groupCues(cues), videoName);
    renderTimeline(cues, videoName);
    switchResultsView(currentResultsView);
  }

  updateAnachronismToolbar(cues);
  updateLookupBanner(cues);
  updateRateLimitBanner(results);
  loadHistory();   // lists a run just analyzed, and its counts after a resume
  holdWhileBatchRuns();
}

// The run's buttons that lead to another analysis, with their titles.
const ANALYZE_BUTTONS = [resetBtn, document.getElementById('rerun-btn')].map(btn => ({ btn, title: btn.title }));
let batchCheck = null;   // the timer of the next check

// Disable them while any batch runs, not only the shown run's: other runs open
// meanwhile too. Checked again until it ended: a run's page doesn't follow it.
async function holdWhileBatchRuns() {
  const jobs = await fetch('/jobs').then(r => r.ok ? r.json() : []).catch(() => []);
  const running = jobs.some(j => j.kind === 'batch' || j.kind === 'batch_resume');
  for (const { btn, title } of ANALYZE_BUTTONS) {
    btn.disabled = running;
    btn.title = running ? 'A batch is still running' : title;
  }
  clearTimeout(batchCheck);
  if (running && resultsView.style.display !== 'none') batchCheck = setTimeout(holdWhileBatchRuns, 5000);
}

// Show a resume prompt while cues are pending: a provider hit its limit,
// couldn't be reached or failed on them (wrong keys fail the run instead).
function updateRateLimitBanner(results) {
  const banner = document.getElementById('ratelimit-banner');
  if (!banner) return;
  const cues = results.cues || [];
  const identified = cues.filter(c => c.title).length;
  const pending = cues.filter(c => c.pending).length;
  if (!pending) { banner.style.display = 'none'; return; }
  document.getElementById('ratelimit-text').textContent =
    `A provider hit its limit, couldn't be reached or failed. ${identified} of ${cues.length} identified; ${pending} still pending.`;
  banner.style.display = 'flex';
  document.getElementById('resume-btn').disabled = false;
}

// The works whose composer lookup failed, as when MusicBrainz was busy, and
// that weren't given one by hand since: looking them up again may find them.
function updateLookupBanner(cues) {
  const banner = document.getElementById('lookup-banner');
  const n = groupCues(cues).filter(g => g.enr.lookup_error && !g.enr.composer).length;
  if (!n) { banner.style.display = 'none'; return; }
  document.getElementById('lookup-text').textContent = n === 1
    ? 'The composer lookup failed for 1 work (its details say why). Looking it up again may find it.'
    : `The composer lookup failed for ${n} works (their details say why). Looking them up again may find them.`;
  banner.style.display = 'flex';
}

document.getElementById('lookup-again-btn').addEventListener('click', async () => {
  const btn = document.getElementById('lookup-again-btn');
  const text = document.getElementById('lookup-text');
  const video = currentVideoName;
  btn.disabled = true;
  text.textContent = 'Looking up again… While MusicBrainz is busy, this can take a few minutes.';
  try {
    const r = await fetch(`/results/${encodeURIComponent(video)}/lookups`, { method: 'POST' });
    if (!r.ok) throw new Error('server returned ' + r.status);
    const { results } = await r.json();
    if (video !== currentVideoName) return;  // another run is shown now
    // The cues as saved, as saveCues takes them: re-rendered once no cell is
    // being edited.
    const saved = new Map(results.cues.map(c => [c.segment_id, c]));
    (currentResults.cues || []).forEach(c => Object.assign(c, saved.get(c.segment_id)));
    if (!document.querySelector('input.cell-edit')) rerenderResults();
    else updateLookupBanner(currentResults.cues);
  } catch (err) {
    if (video === currentVideoName) text.textContent = 'Could not look up again: ' + err.message;
  } finally {
    btn.disabled = false;
  }
});

function setResumeRunning(on) {
  resumeRunning = on;
  document.getElementById('tracks-body').classList.toggle('locked', on);
  // Opening or deleting a run would pull the page from under the resume.
  document.getElementById('history-panel').classList.toggle('locked', on);
}

function resumeDetection() {
  if (!currentVideoName) return;
  const btn = document.getElementById('resume-btn');
  const text = document.getElementById('ratelimit-text');
  // Continue with the run's own providers; older runs didn't save them.
  const providers = currentResults?.providers || selectedProviders();
  const missing = providersMissingKeys(providers);
  if (missing.length) {
    alert(`API keys missing for ${missing.join(' and ')}. Add them under Settings → API keys.`);
    document.getElementById('settings-panel').open = true;
    document.getElementById('api-keys').open = true;
    return;
  }
  btn.disabled = true;
  setResumeRunning(true);
  fetch(`/resume/${encodeURIComponent(currentVideoName)}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ api: providers.join(',') || 'acrcloud' }),
  }).then(async res => {
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      // E.g. the run was deleted.
      text.textContent = 'Resume failed: ' + (typeof body.detail === 'string' ? body.detail : `HTTP ${res.status}`);
      btn.disabled = false;
      setResumeRunning(false);
      return;
    }
    followResume(body.job_id);
  }).catch(err => { text.textContent = 'Resume failed: ' + err.message; btn.disabled = false; setResumeRunning(false); });
}
document.getElementById('resume-btn').addEventListener('click', resumeDetection);

// Show the progress of the shown run's resume job `jobId` in its banner, from
// its start, also of one already under way (the page reloaded), until it ends.
async function followResume(jobId) {
  const btn = document.getElementById('resume-btn');
  const text = document.getElementById('ratelimit-text');
  btn.disabled = true;
  setResumeRunning(true);
  let finished = false;
  const onEvent = ev => {
    if (ev.step === 'resuming') text.textContent = `Resuming identification... ${ev.detail}`;
    else if (ev.step === 'enriching') text.textContent = `Identifying composers... ${ev.detail}`;
    else if (ev.step === 'done') {
      finished = true;
      setResumeRunning(false);
      showResults(ev.results);   // re-renders + refreshes the banner
    } else if (ev.step === 'error') {
      finished = true;
      text.textContent = 'Resume failed: ' + (ev.detail || 'unknown error');
      btn.disabled = false;
      setResumeRunning(false);
    }
  };
  try {
    const res = await fetch(`/jobs/${encodeURIComponent(jobId)}/events`);
    if (!res.ok) throw new Error('HTTP ' + res.status);
    await readEvents(res, onEvent, (err, part) => {
      console.error('Could not handle server event', part, err);
      text.textContent = 'Could not display an update from the server: ' + err.message;
    });
    // Ended without "done"/"error": the server dropped the connection.
    if (!finished) {
      text.textContent = 'Resume failed: the server closed the connection before finishing.';
      btn.disabled = false;
      setResumeRunning(false);
    }
  } catch (err) {
    text.textContent = 'Resume connection lost: ' + err.message;
    btn.disabled = false;
    setResumeRunning(false);
  }
}

function updateAnachronismToolbar(cues) {
  const toolbar = document.getElementById('results-toolbar');
  const label = document.getElementById('anachronism-toggle-label');
  if (!toolbar) return;
  const n = cues.filter(c => c.anachronistic).length;
  if (n === 0) { toolbar.style.display = 'none'; return; }
  toolbar.style.display = 'flex';
  label.textContent = `Hide ${n} temporally implausible match${n === 1 ? '' : 'es'}`;
}

document.getElementById('opt-hide-anachronism').addEventListener('change', function() {
  resultsBody.classList.toggle('hide-anachronism', this.checked);
  document.getElementById('tracks-body').classList.toggle('hide-anachronism', this.checked);
});

// Analyze the shown run's stored video again with the current settings.
document.getElementById('rerun-btn').addEventListener('click', () => {
  if (selectedProviders().length === 0) {
    alert('Select at least one detection provider in Settings.');
    return;
  }
  const missing = providersMissingKeys();
  if (missing.length) {
    alert(`API keys missing for ${missing.join(' and ')}. Add them under Settings → API keys, or unselect the provider.`);
    document.getElementById('settings-panel').open = true;
    document.getElementById('api-keys').open = true;
    return;
  }
  startAnalysis(null, null, currentVideoName);
});

function showStartPage() {
  filmConfirm.style.display = 'none';
  dropZone.style.display = 'block';
  progressView.style.display = 'none';
  resultsView.style.display = 'none';
  waveformContainer.style.display = 'none';
  setupVideo(null, null);
  fileInput.value = '';
  loadHistory();
}
resetBtn.addEventListener('click', showStartPage);
