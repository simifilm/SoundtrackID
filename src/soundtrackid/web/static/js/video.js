// The video preview and its filmstrip, synced to the waveform.

let filmstripSprite   = null;   // loaded sprite Image
let filmstripMeta     = null;   // {count, thumb_width, thumb_height}
let hasVideo          = false;
let videoFps          = null;   // frames per second, for stepping frame by frame
let activeSegmentEnd  = null;   // when playing a cue, pause the video at this time

// Collapse / expand the video preview (chevron rotation handled in CSS).
function setVideoCollapsed(collapsed) {
  videoWrap.classList.toggle('collapsed', collapsed);
  videoToggle.setAttribute('aria-expanded', String(!collapsed));
}
videoToggle.addEventListener('click', () => setVideoCollapsed(!videoWrap.classList.contains('collapsed')));

// ── Video preview (shared player synced to the timeline) ──────────────────────
function setupVideo(results, videoName) {
  const v = results && results.video;
  videoNotice.hidden = true;
  if (v && videoName) {
    hasVideo = true;
    videoFps = v.fps || 25;   // runs analysed before the rate was stored
    videoEl.src = `/output/${encodeURIComponent(videoName)}/video`;
    videoWrap.style.display = 'block';
    setVideoCollapsed(false);
    if (v.filmstrip) {
      filmstripMeta = v.filmstrip;
      filmstripSprite = new Image();
      filmstripSprite.onload = drawFilmstrip;
      filmstripSprite.src = `/output/${encodeURIComponent(videoName)}/filmstrip`;
      filmstripWrap.style.display = 'block';
    } else {
      filmstripMeta = null; filmstripSprite = null;
      filmstripWrap.style.display = 'none';
    }
  } else {
    hasVideo = false;
    videoWrap.style.display = 'none';
    // Stop playback (removing src alone doesn't halt in-progress audio) and
    // reset the element with load().
    videoEl.pause();
    videoEl.removeAttribute('src');
    videoEl.load();
    filmstripMeta = null; filmstripSprite = null;
    filmstripWrap.style.display = 'none';
    wfPlayhead.style.display = 'none';
    overviewPlayhead.style.display = 'none';
  }
  updatePlayhead();   // the time readout follows this run's video (or its absence)
}

// Say so when the player can't play the file, or plays only its sound: that is
// no error to it, the picture just stays black. A file without a picture has no
// filmstrip either.
videoEl.addEventListener('error', () => { videoNotice.hidden = false; });
videoEl.addEventListener('loadedmetadata', () => {
  if (filmstripMeta && videoEl.videoWidth === 0) videoNotice.hidden = false;
});

function seekVideo(t, play = true) {
  if (!hasVideo || !isFinite(t)) return;
  activeSegmentEnd = null;   // a plain seek carries no stop bound
  try { videoEl.currentTime = Math.max(0, t); } catch (_) {}
  if (play) { const p = videoEl.play(); if (p && p.catch) p.catch(() => {}); }
  updatePlayhead();
}

// Play one detected cue in the shared video player: seek to its start, show the
// image track, and stop automatically at the segment end.
function playSegment(cue) {
  if (!hasVideo) return;
  setVideoCollapsed(false);
  seekVideo(cue.start, true);
  activeSegmentEnd = cue.start + cue.duration;
}

// Player-style clock: m:ss, or h:mm:ss from an hour on.
function fmtClock(secs) {
  const s = Math.floor(secs);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  const ss = String(s % 60).padStart(2, '0');
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`;
}

function updatePlayhead() {
  if (!hasVideo || !wfSamples || wfDuration === 0) {
    wfTime.textContent = wfDuration ? fmtClock(wfDuration) : '';   // no video: total only
    wfPlayhead.style.display = 'none';
    overviewPlayhead.style.display = 'none';
    return;
  }
  const t = Math.min(videoEl.currentTime, wfDuration);
  // The current time also names the frame within its second: .00 to .(fps − 1).
  const frame = String(Math.floor((t % 1) * videoFps)).padStart(2, '0');
  wfTime.textContent = `${fmtClock(t)}.${frame} / ${fmtClock(wfDuration)}`;
  const frac = t / wfDuration;
  wfPlayhead.style.left = (frac * waveformCanvas.clientWidth) + 'px';
  wfPlayhead.style.display = 'block';
  // Overview playhead spans the minimap + filmstrip (both full-width = duration).
  if (filmstripWrap.style.display !== 'none') {
    overviewPlayhead.style.left = (frac * overviewWrap.clientWidth) + 'px';
    overviewPlayhead.style.display = 'block';
  } else {
    overviewPlayhead.style.display = 'none';
  }
}

// Full-width overview strip (like the minimap): a FIXED number of frames spanning
// the whole movie, drawn cover-cropped so nothing stretches. A longer movie just
// means coarser time-spacing, never smaller/squeezed thumbnails.
const FILMSTRIP_H = 54;
const FILMSTRIP_COUNT = 20;    // fixed number of thumbnails shown across the width
function drawFilmstrip() {
  if (!filmstripSprite || !filmstripMeta || filmstripWrap.style.display === 'none') return;
  const W = filmstripCanvas.clientWidth;
  if (W === 0) return;
  const dpr = window.devicePixelRatio || 1;
  filmstripCanvas.width = W * dpr;
  filmstripCanvas.height = FILMSTRIP_H * dpr;
  const ctx = filmstripCanvas.getContext('2d');
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, W, FILMSTRIP_H);
  const tw = filmstripMeta.thumb_width, th = filmstripMeta.thumb_height, count = filmstripMeta.count;
  const nCells = Math.max(1, Math.min(count, FILMSTRIP_COUNT));
  const cellW = W / nCells;
  for (let i = 0; i < nCells; i++) {
    const srcIdx = Math.min(count - 1, Math.floor((i + 0.5) / nCells * count));
    const sx = srcIdx * tw;
    const scale = Math.max(cellW / tw, FILMSTRIP_H / th);  // cover
    const dw = tw * scale, dh = th * scale;
    const dx = i * cellW + (cellW - dw) / 2, dy = (FILMSTRIP_H - dh) / 2;
    ctx.save();
    ctx.beginPath();
    ctx.rect(i * cellW, 0, cellW, FILMSTRIP_H);
    ctx.clip();
    ctx.drawImage(filmstripSprite, sx, 0, tw, th, dx, dy, dw, dh);
    ctx.restore();
  }
}

videoEl.addEventListener('timeupdate', () => {
  updatePlayhead();
  // Stop at the end of a cue that was launched via its Play button.
  if (activeSegmentEnd != null && videoEl.currentTime >= activeSegmentEnd) {
    videoEl.pause();
    activeSegmentEnd = null;
  }
  // While playing and zoomed, keep the waveform playhead within view.
  if (!videoEl.paused && wfZoom > 1 && wfDuration > 0) {
    const fullW = waveformCanvas.clientWidth;
    const scrollW = waveformScroll.clientWidth;
    const x = (videoEl.currentTime / wfDuration) * fullW;
    if (x < waveformScroll.scrollLeft + 40 || x > waveformScroll.scrollLeft + scrollW - 40) {
      waveformScroll.scrollLeft = Math.max(0, Math.min(Math.max(0, fullW - scrollW), x - scrollW / 2));
    }
  }
});

// Click the filmstrip → seek the video there.
filmstripCanvas.addEventListener('click', e => {
  if (!wfDuration) return;
  const rect = filmstripCanvas.getBoundingClientRect();
  const t = ((e.clientX - rect.left) / rect.width) * wfDuration;
  seekVideo(t);
});

// Space plays / pauses the video from anywhere on the page, and ← / → step one
// frame back / forward (pausing it), except while typing in a field. When the
// player has focus, its own controls handle Space (they play / pause too), but
// not the arrows (they'd jump by 1% of the length). They act on a key on its way
// down to the player, so this listens on that way (capture) to stop the arrows first.
document.addEventListener('keydown', e => {
  if (!hasVideo || !['Space', 'ArrowLeft', 'ArrowRight'].includes(e.code)) return;
  const el = e.target;
  if (el.isContentEditable || el.closest('input, textarea, select')) return;
  if (e.code === 'Space') {
    if (el === videoEl) return;
    e.preventDefault();   // no page scroll, no click on a focused button
    if (e.repeat) return;
    if (videoEl.paused) { const p = videoEl.play(); if (p && p.catch) p.catch(() => {}); }
    else videoEl.pause();
  } else {
    if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;   // e.g. Alt+← is browser Back
    e.preventDefault();   // no page scroll
    e.stopPropagation();  // nor the player's own jump
    videoEl.pause();
    // Aim for the middle of the frame, so float rounding can't land on its neighbour.
    const frame = Math.floor(videoEl.currentTime * videoFps) + (e.code === 'ArrowRight' ? 1 : -1);
    seekVideo((frame + 0.5) / videoFps, false);
  }
}, true);
