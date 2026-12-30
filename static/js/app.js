/**
 * AI Pitch Panel — Main client module (Phase 2: auth, CSRF, saved history, jobs, account management).
 * Strictly external JS (no inline handlers) to satisfy strict CSP (`script-src 'self'`).
 */

import { AudioPauseTracker, SectionDraftStore } from '/static/js/audio_metrics.js';
import {
  LocalMediaPipeGazeMonitor,
  LookingAwayTracker,
  analyzeDeliveryText,
  buildPrivateDeliveryNotes,
} from '/static/js/coaching.js';

const $ = (id) => document.getElementById(id);
const SHARK_META = [
  { name: 'Market', role: 'Need & Value', svg: '<svg aria-hidden="true" viewBox="0 0 48 48"><circle cx="24" cy="24" r="21" fill="currentColor" opacity="0.14"/><path d="M12 31l7-8 6 5 11-13" fill="none" stroke="currentColor" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/><path d="M30 15h6v6" fill="none" stroke="currentColor" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/></svg>' },
  { name: 'Code', role: 'Implementation', svg: '<svg aria-hidden="true" viewBox="0 0 48 48"><circle cx="24" cy="24" r="21" fill="currentColor" opacity="0.14"/><path d="M18 17l-7 7 7 7M30 17l7 7-7 7M26 14l-4 20" fill="none" stroke="currentColor" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/></svg>' },
  { name: 'UI/UX', role: 'Flow & Ease', svg: '<svg aria-hidden="true" viewBox="0 0 48 48"><circle cx="24" cy="24" r="21" fill="currentColor" opacity="0.14"/><rect x="12" y="13" width="24" height="22" rx="3" fill="none" stroke="currentColor" stroke-width="3"/><line x1="12" y1="20" x2="36" y2="20" stroke="currentColor" stroke-width="2.5"/><circle cx="19" cy="27" r="2.5" fill="currentColor"/></svg>' },
  { name: 'Logic', role: 'Edge Cases', svg: '<svg aria-hidden="true" viewBox="0 0 48 48"><circle cx="24" cy="24" r="21" fill="currentColor" opacity="0.14"/><circle cx="16" cy="17" r="4" fill="none" stroke="currentColor" stroke-width="3"/><circle cx="32" cy="17" r="4" fill="none" stroke="currentColor" stroke-width="3"/><circle cx="24" cy="33" r="4" fill="none" stroke="currentColor" stroke-width="3"/><path d="M19 20l4 9M29 20l-4 9" stroke="currentColor" stroke-width="2.5"/></svg>' },
  { name: 'Security', role: 'Access & Data', svg: '<svg aria-hidden="true" viewBox="0 0 48 48"><circle cx="24" cy="24" r="21" fill="currentColor" opacity="0.14"/><path d="M24 11l11 4v9c0 7-4.5 11.5-11 14-6.5-2.5-11-7-11-14v-9z" fill="none" stroke="currentColor" stroke-width="3" stroke-linejoin="round"/><path d="M19 24l3.5 3.5L30 20" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></svg>' },
];
const SHARK_NAMES = SHARK_META.map((s) => s.name);

let currentUser = null;
let csrfToken = null;
let projectId = null;
let currentProject = null;
let activeQuestion = null;
let currentSection = 'Problem';
let spokenWords = 0;
let micActive = false;
let audioContext = null;
let audioStream = null;
let audioPollTimer = null;
let mediaRecorder = null;
let recordedChunks = [];
let activeTtsAudio = null;
const pauseTracker = new AudioPauseTracker({ silenceThreshold: 0.015, longPauseMs: 3000 });
const gazeTracker = new LookingAwayTracker({ yawThresholdDeg: 28, pitchThresholdDeg: 22, episodeMs: 2500 });
let gazeMonitor = null;
const draftStore = new SectionDraftStore(window.localStorage);

// Render 5 expressive SVG shark avatars on top
SHARK_META.forEach(({ name, role, svg }) => {
  const card = document.createElement('div');
  card.className = 'shark';
  card.id = `shark-${name}`;
  const iconWrap = document.createElement('span');
  iconWrap.innerHTML = svg;
  const label = document.createElement('span');
  label.className = 'shark-name';
  label.textContent = name;
  const sub = document.createElement('span');
  sub.className = 'shark-role';
  sub.textContent = role;
  const pill = document.createElement('span');
  pill.className = 'speaking-pill';
  pill.textContent = 'Asking';
  card.append(iconWrap, label, sub, pill);
  $('panel').append(card);
});

function showError(msg) {
  $('error-text').textContent = msg;
  $('error-banner').hidden = false;
}

function clearError() {
  $('error-banner').hidden = true;
  $('error-text').textContent = '';
}

function setStatus(msg, busy = false, progressVal = null) {
  $('q').textContent = msg;
  const bar = $('loading-bar');
  bar.hidden = !busy;
  if (progressVal === null) {
    bar.removeAttribute('value');
  } else {
    bar.max = 100;
    bar.value = progressVal;
  }
}

async function withLoading(button, busyLabel, fn) {
  if (button && button.disabled) return;
  const original = button ? button.textContent : '';
  clearError();
  if (button) {
    button.disabled = true;
    button.setAttribute('aria-busy', 'true');
    button.textContent = busyLabel;
  }
  $('loading-bar').hidden = false;
  try {
    return await fn();
  } catch (err) {
    const message = (err && err.detail) || (err && err.message) || 'Something went wrong. Please try again.';
    showError(typeof message === 'string' ? message : JSON.stringify(message));
    setStatus('Action failed. See error message above.', false);
  } finally {
    if (button) {
      button.disabled = false;
      button.removeAttribute('aria-busy');
      button.textContent = original;
    }
    $('loading-bar').hidden = true;
  }
}

async function api(path, { method = 'GET', body = undefined } = {}) {
  const headers = {};
  if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
  }
  if (method !== 'GET' && method !== 'HEAD' && csrfToken) {
    headers['X-CSRF-Token'] = csrfToken;
  }
  const res = await fetch(path, {
    method,
    headers,
    credentials: 'same-origin',
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  let data = null;
  try {
    data = await res.json();
  } catch (_) {
    data = { detail: `Server returned HTTP ${res.status}` };
  }
  if (!res.ok) {
    const detail = typeof data?.detail === 'string'
      ? data.detail
      : Array.isArray(data?.detail)
        ? data.detail.map((d) => d.msg || String(d)).join('; ')
        : `Request failed (HTTP ${res.status})`;
    throw new Error(detail);
  }
  return data;
}

// ---------------- Auth UI & Bootstrap ----------------

function updateAuthUI() {
  const loggedIn = Boolean(currentUser);
  $('auth-section').hidden = loggedIn;
  $('workspace-section').hidden = !loggedIn;
  $('user-bar').hidden = !loggedIn;

  if (loggedIn) {
    $('user-greeting').textContent = `${currentUser.display_name} (${currentUser.email}) · ${currentUser.role}`;
    $('pat-status').textContent = currentUser.has_github_token
      ? 'Private GitHub token is saved (encrypted at rest).'
      : 'No GitHub token saved (public repos work without a token).';
    $('delete-pat-btn').hidden = !currentUser.has_github_token;
    $('admin-panel').hidden = currentUser.role !== 'admin';
  } else {
    projectId = null;
    currentProject = null;
    $('room').hidden = true;
    $('projects-list').replaceChildren();
  }
}

async function bootstrapAuth() {
  try {
    const me = await api('/api/auth/me');
    if (me.authenticated && me.user) {
      currentUser = me.user;
      csrfToken = me.csrf_token;
      updateAuthUI();
      await loadProjectsList();
      if (currentUser.role === 'admin') {
        await loadAdminUsers();
      }
      setStatus('Signed in. Select a saved project or submit a new one.', false);
    } else {
      currentUser = null;
      csrfToken = null;
      updateAuthUI();
      setStatus('Sign in or create an account to start rehearsing.', false);
    }
  } catch (err) {
    showError(`Could not reach server: ${err.message}`);
  }
}

async function loadProjectsList() {
  const res = await api('/api/projects');
  const listEl = $('projects-list');
  listEl.replaceChildren();
  const projects = res.projects || [];
  if (!projects.length) {
    const empty = document.createElement('p');
    empty.className = 'hint';
    empty.textContent = 'No saved projects yet. Submit a project below to begin.';
    listEl.append(empty);
    return;
  }

  projects.forEach((proj) => {
    const item = document.createElement('div');
    item.className = 'project-item';
    const info = document.createElement('div');
    const title = document.createElement('strong');
    title.textContent = proj.description;
    const meta = document.createElement('div');
    meta.className = 'hint';
    meta.textContent = `${proj.live_url} · ${proj.question_count} question(s) · ${proj.attempt_count} attempt(s)`;
    info.append(title, meta);

    const actions = document.createElement('div');
    actions.className = 'row';
    const openBtn = document.createElement('button');
    openBtn.type = 'button';
    openBtn.className = 'secondary';
    openBtn.textContent = 'Open';
    openBtn.addEventListener('click', async () => {
      await withLoading(openBtn, 'Opening…', async () => {
        const full = await api(`/api/projects/${proj.id}`);
        renderProject(full);
        setStatus(`Loaded saved project: ${full.description}`, false);
      });
    });

    const delBtn = document.createElement('button');
    delBtn.type = 'button';
    delBtn.className = 'danger-btn';
    delBtn.textContent = 'Delete';
    delBtn.addEventListener('click', async () => {
      await withLoading(delBtn, 'Deleting…', async () => {
        await api(`/api/projects/${proj.id}`, { method: 'DELETE' });
        if (projectId === proj.id) {
          projectId = null;
          currentProject = null;
          $('room').hidden = true;
        }
        await loadProjectsList();
        setStatus('Project deleted permanently.', false);
      });
    });

    actions.append(openBtn, delBtn);
    item.append(info, actions);
    listEl.append(item);
  });
}

async function loadAdminUsers() {
  try {
    const res = await api('/api/admin/users');
    const container = $('admin-users-list');
    container.replaceChildren();
    (res.users || []).forEach((u) => {
      const row = document.createElement('div');
      row.className = 'project-item';
      const label = document.createElement('span');
      label.textContent = `${u.display_name} (${u.email}) — ${u.role}`;
      const sel = document.createElement('select');
      sel.setAttribute('aria-label', `Role for ${u.email}`);
      sel.add(new Option('employee', 'employee'));
      sel.add(new Option('admin', 'admin'));
      sel.value = u.role;
      sel.addEventListener('change', async () => {
        try {
          await api(`/api/admin/users/${u.id}/role`, { method: 'PATCH', body: { role: sel.value } });
          await loadAdminUsers();
          setStatus(`Updated role for ${u.email} to ${sel.value}.`, false);
        } catch (err) {
          showError(err.message);
          await loadAdminUsers();
        }
      });
      row.append(label, sel);
      container.append(row);
    });
  } catch (_) {}
}

// ---------------- Auth Event Handlers ----------------

$('dismiss-error').addEventListener('click', clearError);

$('toggle-login-pw').addEventListener('click', () => {
  const input = $('login-password');
  const btn = $('toggle-login-pw');
  const show = input.type === 'password';
  input.type = show ? 'text' : 'password';
  btn.setAttribute('aria-pressed', String(show));
  btn.textContent = show ? 'Hide' : 'Show';
});

$('toggle-reg-pw').addEventListener('click', () => {
  const input = $('reg-password');
  const btn = $('toggle-reg-pw');
  const show = input.type === 'password';
  input.type = show ? 'text' : 'password';
  btn.setAttribute('aria-pressed', String(show));
  btn.textContent = show ? 'Hide' : 'Show';
});

$('register-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  await withLoading($('register-btn'), 'Creating account…', async () => {
    const res = await api('/api/auth/register', {
      method: 'POST',
      body: {
        email: $('reg-email').value.trim(),
        display_name: $('reg-name').value.trim(),
        password: $('reg-password').value,
      },
    });
    currentUser = res.user;
    csrfToken = res.csrf_token;
    $('reg-password').value = '';
    updateAuthUI();
    await loadProjectsList();
    if (currentUser.role === 'admin') await loadAdminUsers();
    setStatus(`Welcome, ${currentUser.display_name}! Submit a project to begin.`, false);
  });
});

$('login-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  await withLoading($('login-btn'), 'Signing in…', async () => {
    const res = await api('/api/auth/login', {
      method: 'POST',
      body: {
        email: $('login-email').value.trim(),
        password: $('login-password').value,
      },
    });
    currentUser = res.user;
    csrfToken = res.csrf_token;
    $('login-password').value = '';
    updateAuthUI();
    await loadProjectsList();
    if (currentUser.role === 'admin') await loadAdminUsers();
    setStatus(`Signed in as ${currentUser.display_name}.`, false);
  });
});

$('logout-btn').addEventListener('click', async () => {
  await withLoading($('logout-btn'), 'Signing out…', async () => {
    await api('/api/auth/logout', { method: 'POST' });
    currentUser = null;
    csrfToken = null;
    updateAuthUI();
    setStatus('Signed out.', false);
  });
});

$('pat-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const tok = $('pat-input').value.trim();
  if (!tok) return;
  await withLoading($('save-pat-btn'), 'Encrypting & saving…', async () => {
    await api('/api/account/github-token', { method: 'POST', body: { token: tok } });
    $('pat-input').value = '';
    currentUser.has_github_token = true;
    updateAuthUI();
    setStatus('GitHub token encrypted and saved.', false);
  });
});

$('delete-pat-btn').addEventListener('click', async () => {
  await withLoading($('delete-pat-btn'), 'Removing…', async () => {
    await api('/api/account/github-token', { method: 'DELETE' });
    currentUser.has_github_token = false;
    updateAuthUI();
    setStatus('GitHub token removed.', false);
  });
});

// Delete my data dialog
const deleteDataDialog = $('delete-account-dialog');
$('delete-account-open').addEventListener('click', () => {
  $('delete-account-pw').value = '';
  deleteDataDialog.showModal();
});

$('delete-account-confirm-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const pw = $('delete-account-pw').value;
  if (!pw) return;
  await withLoading($('delete-account-confirm-btn'), 'Deleting all data…', async () => {
    await api('/api/account', { method: 'DELETE', body: { password: pw } });
    deleteDataDialog.close();
    try { window.localStorage.clear(); } catch (_) {}
    currentUser = null;
    csrfToken = null;
    updateAuthUI();
    setStatus('Your account and all project data have been permanently deleted.', false);
  });
});

$('delete-account-cancel').addEventListener('click', () => deleteDataDialog.close());

// ---------------- Project & Pitch Room ----------------

function renderTranscript(project) {
  const container = $('section-transcript');
  container.replaceChildren();
  const history = project?.pitch_history || [];
  const questions = project?.questions || [];
  if (!history.length && !questions.length) return;

  const heading = document.createElement('h3');
  heading.textContent = 'Saved session transcript';
  container.append(heading);

  history.forEach((turn) => {
    const div = document.createElement('div');
    div.className = 'transcript-item';
    const meta = document.createElement('strong');
    meta.textContent = `You (${turn.section} · ${turn.visitor}): `;
    const body = document.createElement('span');
    body.textContent = turn.text;
    div.append(meta, body);
    container.append(div);
  });

  questions.forEach((q) => {
    const div = document.createElement('div');
    div.className = 'transcript-item';
    const meta = document.createElement('strong');
    meta.textContent = `${q.shark} Shark (${q.section}): `;
    const body = document.createElement('span');
    body.textContent = q.question;
    const ev = document.createElement('div');
    ev.className = 'hint';
    ev.textContent = `Evidence: ${q.evidence}`;
    div.append(meta, body, ev);

    if (q.employee_answer) {
      const aDiv = document.createElement('div');
      aDiv.style.marginTop = '.35rem';
      aDiv.textContent = `Your answer: ${q.employee_answer} — Verdict: ${q.answer_verdict || 'reviewed'}`;
      div.append(aDiv);
      if (q.answer_feedback) {
        const fb = document.createElement('div');
        fb.className = 'hint';
        fb.textContent = `Coach feedback: ${q.answer_feedback}`;
        div.append(fb);
      }
    }
    if (q.followup_question) {
      const fq = document.createElement('div');
      fq.style.marginTop = '.35rem';
      fq.textContent = `Follow-up (${q.shark}): ${q.followup_question}`;
      div.append(fq);
      if (q.followup_answer) {
        const fa = document.createElement('div');
        fa.className = 'hint';
        fa.textContent = `Your follow-up: ${q.followup_answer} — Verdict: ${q.followup_verdict || 'reviewed'}`;
        div.append(fa);
      }
    }
    container.append(div);
  });
}

function renderActiveQuestion(qObj, deliberation = null, modReason = '') {
  const box = $('active-question-box');
  if (!qObj || !qObj.id) {
    activeQuestion = null;
    box.hidden = true;
    return;
  }
  activeQuestion = qObj;
  box.hidden = false;
  const isFollowupStage = Boolean(qObj.employee_answer && qObj.followup_question && !qObj.followup_answer);
  const isDone = Boolean(qObj.employee_answer && (!qObj.followup_question || qObj.followup_answer));

  $('aq-title').textContent = isFollowupStage
    ? `${qObj.shark} Shark — Follow-up Question`
    : `${qObj.shark} Shark (${qObj.section})`;
  $('aq-question').textContent = isFollowupStage ? qObj.followup_question : qObj.question;
  $('aq-evidence').textContent = `Cited evidence: ${qObj.evidence}` + (modReason ? ` · Moderator: ${modReason}` : '');
  $('answer-label').textContent = isFollowupStage ? 'Your follow-up answer (final round)' : 'Your answer to the shark';
  $('answer-form').hidden = isDone;
  $('answer-input').value = '';

  const fbBox = $('aq-feedback');
  if (qObj.answer_feedback || qObj.followup_feedback) {
    fbBox.hidden = false;
    const parts = [];
    if (qObj.answer_verdict) {
      parts.push(`Answer verdict: ${qObj.answer_verdict.toUpperCase()} — ${qObj.answer_feedback}`);
    }
    if (qObj.followup_verdict) {
      parts.push(`Follow-up verdict: ${qObj.followup_verdict.toUpperCase()} — ${qObj.followup_feedback}`);
    }
    if (qObj.better_answer) {
      parts.push(`Stronger phrasing: ${qObj.better_answer}`);
    }
    fbBox.textContent = parts.join('\n');
  } else {
    fbBox.hidden = true;
  }

  if (Array.isArray(deliberation) && deliberation.length) {
    $('deliberation-details').hidden = false;
    const list = $('deliberation-list');
    list.replaceChildren();
    deliberation.forEach((d) => {
      const p = document.createElement('div');
      p.textContent = d.has_doubt
        ? `${d.shark} (severity ${d.severity}/10): ${d.question} [${d.evidence}]`
        : `${d.shark}: No doubt raised.`;
      list.append(p);
    });
  }
}

function renderProject(p) {
  currentProject = p;
  projectId = p.id;
  $('room').hidden = false;
  $('outline').textContent = (p.outline || []).join('\n');

  const secCount = p.secret_findings_count || 0;
  $('secret-summary').textContent = secCount > 0
    ? `Secret scanner redacted ${secCount} potential secret(s) before storing or sending code to the AI.`
    : 'Secret scanner found no exposed secrets in scanned source files.';

  const repoShort = p.commit_sha ? p.commit_sha.slice(0, 7) : 'none';
  const depShort = p.deployed_commit ? p.deployed_commit.slice(0, 12) : 'not exposed';
  const isoMode = p.exploration?.isolation_mode ? ` · Explorer: ${p.exploration.isolation_mode}` : '';
  const loginNote = p.exploration?.login?.performed ? ` · Login: ${p.exploration.login.detail}` : '';
  $('evidence-meta').textContent =
    `ChromaDB indexed chunks: ${p.indexed_chunks || 0} · Repo commit: ${repoShort} · ` +
    `Deployed commit: ${depShort} (${p.commit_match || 'untested'})${isoMode}${loginNote}`;

  const gallery = $('screenshots-gallery');
  gallery.replaceChildren();
  const shots = p.screenshots || [];
  shots.forEach((s) => {
    const fig = document.createElement('figure');
    fig.style.margin = '0';
    const img = document.createElement('img');
    img.src = s.url;
    img.alt = `Screenshot of ${s.path}`;
    img.style.width = '100%';
    img.style.borderRadius = '6px';
    img.style.border = '1px solid var(--border)';
    const cap = document.createElement('figcaption');
    cap.className = 'hint';
    cap.textContent = `${s.path} (${s.http_status ?? 'ok'})`;
    fig.append(img, cap);
    gallery.append(fig);
  });

  // Update centre App View stage inside Pitch Room
  const stageTabs = $('stage-shot-tabs');
  if (stageTabs) {
    stageTabs.replaceChildren();
    if (!shots.length) {
      $('stage-placeholder').hidden = false;
      $('stage-img').hidden = true;
      $('stage-caption').hidden = true;
    } else {
      const showShot = (s) => {
        $('stage-placeholder').hidden = true;
        $('stage-img').src = s.url;
        $('stage-img').alt = `Live app view of ${s.path}`;
        $('stage-img').hidden = false;
        $('stage-caption').textContent = `${s.label || s.path} (${s.path} · HTTP ${s.http_status ?? 'ok'})`;
        $('stage-caption').hidden = false;
      };
      shots.slice(0, 6).forEach((s, i) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'secondary';
        btn.style.minBlockSize = '36px';
        btn.style.padding = '.25rem .6rem';
        btn.textContent = s.path;
        btn.addEventListener('click', () => showShot(s));
        stageTabs.append(btn);
        if (i === 0) showShot(s);
      });
    }
  }

  // Sync server-persisted drafts into local store
  if (p.drafts) {
    Object.entries(p.drafts).forEach(([sec, val]) => {
      if (typeof val === 'string') draftStore.save(projectId, sec, val);
    });
  }

  const factsEl = $('facts');
  factsEl.replaceChildren();
  if (!p.features || !p.features.length) {
    factsEl.textContent = 'No routes detected. The sharks will still search the repository code.';
  } else {
    p.features.forEach((f, idx) => {
      const row = document.createElement('div');
      row.className = 'fact-row';

      const chkWrap = document.createElement('label');
      chkWrap.className = 'checkbox-inline';
      const chk = document.createElement('input');
      chk.type = 'checkbox';
      chk.className = 'route-approve';
      chk.dataset.index = String(idx);
      chk.dataset.risk = f.risk_level || 'safe';
      chk.checked = Boolean(f.approved);
      const testable = f.prefix_resolved !== false && (f.method === 'get' || f.method === 'route' || f.method === 'head') && f.risk_level !== 'untestable';
      chk.disabled = !testable;
      chk.setAttribute('aria-label', `Approve probing ${f.name}`);
      chkWrap.append(chk);

      const sel = document.createElement('select');
      sel.setAttribute('aria-label', `Status for ${f.name}`);
      ['working', 'partial', 'untested', 'planned', 'not found'].forEach((v) => sel.add(new Option(v, v)));
      sel.value = f.status || 'untested';
      sel.addEventListener('change', async () => {
        sel.disabled = true;
        try {
          const updated = await api(`/api/projects/${projectId}/feature`, {
            method: 'POST',
            body: { index: idx, status: sel.value },
          });
          renderProject(updated);
        } catch (err) {
          showError(err.message);
        } finally {
          sel.disabled = false;
        }
      });

      const info = document.createElement('div');
      const nameSpan = document.createElement('strong');
      nameSpan.textContent = f.name;
      const evSpan = document.createElement('span');
      evSpan.className = 'hint';
      evSpan.textContent = ` (${f.evidence})`;
      info.append(nameSpan, evSpan);

      if (f.risk_level === 'safe') {
        const b = document.createElement('span');
        b.className = 'badge badge-safe';
        b.textContent = 'safe GET';
        info.append(b);
      } else if (f.risk_level === 'side_effect') {
        const b = document.createElement('span');
        b.className = 'badge badge-warn';
        b.textContent = 'side-effect caution';
        info.append(b);
      } else if (f.risk_level === 'untestable') {
        const b = document.createElement('span');
        b.className = 'badge badge-muted';
        b.textContent = 'untestable';
        info.append(b);
      }

      if (f.measured_status) {
        const m = document.createElement('span');
        m.className = 'badge badge-muted';
        m.textContent = f.employee_override
          ? `measured: ${f.measured_status} · your override: ${f.employee_override}`
          : `measured: ${f.measured_status}`;
        info.append(m);
      }
      if (f.risk_warning) {
        const warn = document.createElement('div');
        warn.className = 'hint';
        warn.textContent = f.risk_warning;
        info.append(warn);
      }

      row.append(chkWrap, sel, info);
      factsEl.append(row);
    });
  }

  renderTranscript(p);
  currentSection = $('section').value;
  $('active-section-label').textContent = currentSection;
  $('text').value = draftStore.load(projectId, currentSection);
}

$('text').addEventListener('input', () => {
  if (projectId) draftStore.save(projectId, currentSection, $('text').value);
});

$('section').addEventListener('change', async () => {
  const outgoing = currentSection;
  const outgoingText = $('text').value;
  if (projectId) {
    draftStore.save(projectId, outgoing, outgoingText);
    api(`/api/projects/${projectId}/draft`, {
      method: 'POST',
      body: { section: outgoing, text: outgoingText },
    }).catch(() => {});
  }
  currentSection = $('section').value;
  $('active-section-label').textContent = currentSection;
  $('text').value = projectId ? draftStore.load(projectId, currentSection) : '';
  $('interim-text').textContent = '';
});

// Submit project via background job with live progress polling
async function pollJob(jobId) {
  while (true) {
    const job = await api(`/api/jobs/${jobId}`);
    setStatus(`${job.step} (${job.progress}%)`, true, job.progress);
    if (job.status === 'completed') {
      return job.result;
    }
    if (job.status === 'failed') {
      throw new Error(job.error || 'Background job failed');
    }
    await new Promise((r) => setTimeout(r, 350));
  }
}

$('project-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  await withLoading($('study'), 'Studying project…', async () => {
    setStatus('Starting background analysis job…', true, 5);
    const testUser = $('test-username')?.value.trim();
    const testPass = $('test-password')?.value || '';
    const testAccount = (testUser && testPass)
      ? { login_url: $('test-login-url')?.value.trim() || '/login', username: testUser, password: testPass }
      : null;
    const { job_id } = await api('/api/projects/jobs', {
      method: 'POST',
      body: {
        repo: $('repo').value.trim(),
        url: $('url').value.trim(),
        description: $('desc').value.trim(),
        consent: $('ok').checked,
        test_account: testAccount,
      },
    });
    const proj = await pollJob(job_id);
    renderProject(proj);
    await loadProjectsList();
    setStatus('Repository analyzed and saved. Approve safe routes for demo check or start pitching!', false);
  });
});

$('select-safe').addEventListener('click', () => {
  document.querySelectorAll('.route-approve').forEach((el) => {
    if (!el.disabled && el.dataset.risk === 'safe') el.checked = true;
  });
});

$('clear-selection').addEventListener('click', () => {
  document.querySelectorAll('.route-approve').forEach((el) => { el.checked = false; });
});

$('check').addEventListener('click', async () => {
  if (!projectId) return;
  const approvedIndices = Array.from(document.querySelectorAll('.route-approve'))
    .filter((el) => el.checked && !el.disabled)
    .map((el) => Number(el.dataset.index));

  if (!approvedIndices.length) {
    showError('Select at least one route checkbox to approve before running demo check.');
    return;
  }

  await withLoading($('check'), 'Checking approved routes…', async () => {
    setStatus(`Probing ${approvedIndices.length} approved route(s)…`, true);
    const updated = await api(`/api/projects/${projectId}/recheck`, {
      method: 'POST',
      body: { approved_indices: approvedIndices },
    });
    renderProject(updated);
    setStatus('Demo check completed on approved routes.', false);
  });
});

$('pitch-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  if (!projectId) return;
  const pitchText = $('text').value.trim();
  if (!pitchText) {
    showError('Enter or speak your pitch for this section first.');
    $('text').focus();
    return;
  }

  await withLoading($('ask'), 'Sharks are thinking…', async () => {
    SHARK_NAMES.forEach((n) => $(`shark-${n}`)?.classList.remove('on'));
    setStatus('The sharks are reviewing your claims against code and app evidence…', true);

    const ans = await api(`/api/projects/${projectId}/pitch`, {
      method: 'POST',
      body: {
        section: currentSection,
        text: pitchText,
        visitor: $('visitor').value,
        language: $('lang').value,
      },
    });

    draftStore.clear(projectId, currentSection);
    $('text').value = '';
    $('interim-text').textContent = '';

    const refreshed = await api(`/api/projects/${projectId}/report`);
    renderProject(refreshed);
    await loadProjectsList();

    if (!ans.shark) {
      renderActiveQuestion(null);
      setStatus(ans.reason || 'No new doubt. Carry on to the next section.', false);
      return;
    }
    $(`shark-${ans.shark}`)?.classList.add('on');
    renderActiveQuestion(ans, ans.deliberation, ans.moderator_reason);
    setStatus(`${ans.shark}: ${ans.question}`, false);
    speakLocally(ans.question, $('lang').value);
  });
});

async function speakLocally(text, lang) {
  if (!$('tts-toggle')?.checked || !text) return;
  try {
    if (activeTtsAudio) {
      activeTtsAudio.pause();
      activeTtsAudio = null;
    }
    const headers = { 'Content-Type': 'application/json' };
    if (csrfToken) headers['X-CSRF-Token'] = csrfToken;
    const res = await fetch('/api/voice/speak', {
      method: 'POST',
      headers,
      credentials: 'same-origin',
      body: JSON.stringify({ text, language: lang }),
    });
    if (!res.ok) return; // Clean fallback: full question is already shown on screen
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const audio = new Audio(url);
    activeTtsAudio = audio;
    audio.onended = () => URL.revokeObjectURL(url);
    audio.onerror = () => URL.revokeObjectURL(url);
    audio.play().catch(() => URL.revokeObjectURL(url));
  } catch (_) {
    // On-screen text fallback is always displayed
  }
}

$('answer-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  if (!projectId || !activeQuestion?.id) return;
  const text = $('answer-input').value.trim();
  if (!text) {
    showError('Enter your answer before submitting.');
    return;
  }
  const isFollowup = Boolean(activeQuestion.employee_answer && activeQuestion.followup_question && !activeQuestion.followup_answer);
  const endpoint = isFollowup
    ? `/api/projects/${projectId}/questions/${activeQuestion.id}/followup`
    : `/api/projects/${projectId}/questions/${activeQuestion.id}/answer`;

  await withLoading($('answer-submit'), 'Evaluating answer…', async () => {
    setStatus(`${activeQuestion.shark} Shark is evaluating your answer against evidence…`, true);
    const res = await api(endpoint, { method: 'POST', body: { answer: text } });
    const refreshed = await api(`/api/projects/${projectId}/report`);
    renderProject(refreshed);
    const updatedQ = (refreshed.questions || []).find((q) => q.id === activeQuestion.id) || activeQuestion;
    renderActiveQuestion(updatedQ);
    if (res.needs_followup && res.followup_question) {
      setStatus(`${res.shark} follow-up: ${res.followup_question}`, false);
    } else {
      setStatus(`Answer rated ${res.verdict.toUpperCase()}. ${res.feedback}`, false);
    }
  });
});

// Camera consent native dialog + local MediaPipe FaceLandmarker looking-away monitor
const camDialog = $('camera-consent-dialog');
$('cambtn').addEventListener('click', () => {
  if ($('cam').srcObject) {
    gazeMonitor?.stop();
    gazeMonitor = null;
    $('cam').srcObject.getTracks().forEach((t) => t.stop());
    $('cam').srcObject = null;
    $('cam').hidden = true;
    $('gaze-status').textContent = '';
    $('cambtn').textContent = 'Turn on camera';
    return;
  }
  camDialog.showModal();
});

camDialog.addEventListener('close', async () => {
  const choice = camDialog.returnValue;
  camDialog.returnValue = '';
  if (choice !== 'confirm') return;
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ video: true });
    $('cam').srcObject = stream;
    $('cam').hidden = false;
    $('cambtn').textContent = 'Turn off camera';
    gazeTracker.reset();
    gazeMonitor = new LocalMediaPipeGazeMonitor($('cam'), gazeTracker, (msg) => {
      $('gaze-status').textContent = msg;
    });
    gazeMonitor.start().catch(() => {
      $('gaze-status').textContent = 'Camera preview active (local only · MediaPipe gaze model unavailable).';
    });
  } catch (err) {
    showError(`Could not access camera: ${err.message || err}`);
  }
});

// Local server STT via MediaRecorder + Web Audio RMS silence detector (zero cloud speech APIs)
async function startAudioMonitorAndRecorder() {
  if (!navigator.mediaDevices?.getUserMedia) {
    throw new Error('Microphone API unavailable in this browser.');
  }
  audioStream = await navigator.mediaDevices.getUserMedia({ audio: true });
  const AudioCtx = window.AudioContext || window.webkitAudioContext;
  audioContext = new AudioCtx();
  const source = audioContext.createMediaStreamSource(audioStream);
  const analyser = audioContext.createAnalyser();
  analyser.fftSize = 1024;
  source.connect(analyser);
  const buf = new Float32Array(analyser.fftSize);
  audioPollTimer = setInterval(() => {
    analyser.getFloatTimeDomainData(buf);
    pauseTracker.pushRms(AudioPauseTracker.computeRms(buf), performance.now());
  }, 100);

  recordedChunks = [];
  const mimeCandidates = ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/mp4'];
  const chosenMime = mimeCandidates.find((m) => window.MediaRecorder?.isTypeSupported?.(m)) || '';
  mediaRecorder = chosenMime ? new MediaRecorder(audioStream, { mimeType: chosenMime }) : new MediaRecorder(audioStream);
  mediaRecorder.ondataavailable = (ev) => {
    if (ev.data && ev.data.size > 0) recordedChunks.push(ev.data);
  };
  mediaRecorder.start(250);
}

function stopAudioMonitor() {
  if (audioPollTimer) { clearInterval(audioPollTimer); audioPollTimer = null; }
  if (audioStream) { audioStream.getTracks().forEach((t) => t.stop()); audioStream = null; }
  if (audioContext) { audioContext.close().catch(() => {}); audioContext = null; }
}

async function transcribeRecordedAudio() {
  if (!recordedChunks.length) return;
  const mime = mediaRecorder?.mimeType || 'audio/webm';
  const ext = mime.includes('ogg') ? 'ogg' : mime.includes('mp4') ? 'mp4' : 'webm';
  const blob = new Blob(recordedChunks, { type: mime });
  recordedChunks = []; // Immediately drop in-memory recording reference

  const form = new FormData();
  form.append('audio', blob, `pitch.${ext}`);
  form.append('language', $('lang').value);

  const headers = {};
  if (csrfToken) headers['X-CSRF-Token'] = csrfToken;

  setStatus('Transcribing locally on our server (audio is never stored)…', true);
  const res = await fetch('/api/voice/transcribe', {
    method: 'POST',
    headers,
    credentials: 'same-origin',
    body: form,
  });
  const data = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
  if (!res.ok) {
    throw new Error(data.detail || `Local transcription failed (HTTP ${res.status})`);
  }
  const clean = (data.text || '').trim();
  if (clean) {
    $('text').value = ($('text').value + ' ' + clean).trim() + ' ';
    spokenWords += clean.split(/\s+/).length;
    if (projectId) draftStore.save(projectId, currentSection, $('text').value);
    setStatus(`Transcribed locally (${data.detected_language}). Review or edit before asking the sharks.`, false);
  } else {
    setStatus('No speech detected in clip. Try again or type directly.', false);
  }
}

$('mic').addEventListener('click', async () => {
  if (micActive) {
    micActive = false;
    $('mic').textContent = 'Start local mic';
    $('mic').setAttribute('aria-pressed', 'false');
    $('interim-text').textContent = '';

    await withLoading($('mic'), 'Transcribing locally…', async () => {
      if (mediaRecorder && mediaRecorder.state !== 'inactive') {
        await new Promise((resolve) => {
          mediaRecorder.onstop = resolve;
          mediaRecorder.stop();
        });
      }
      stopAudioMonitor();
      await transcribeRecordedAudio();
    });
    return;
  }

  if (typeof window.MediaRecorder === 'undefined') {
    showError('Audio recording is not supported in this browser. Please type your pitch.');
    return;
  }

  clearError();
  try {
    await startAudioMonitorAndRecorder();
  } catch (err) {
    showError(`Microphone permission error: ${err.message || err}. You can type your pitch instead.`);
    return;
  }

  micActive = true;
  $('mic').textContent = 'Stop & transcribe locally';
  $('mic').setAttribute('aria-pressed', 'true');
  $('interim-text').textContent = 'Recording locally… click "Stop & transcribe locally" when finished.';
  setStatus('Recording audio locally (stays on our server)…', false);
});

function renderStructuredReport(p) {
  const cr = p.coaching_report;
  if (!cr) return;
  $('report-panel').hidden = false;

  // 1. Readiness score & explainable reasons
  const rd = $('report-readiness');
  rd.replaceChildren();
  const scoreH = document.createElement('h4');
  scoreH.textContent = `Readiness score: ${cr.readiness_score} / 100`;
  const ulR = document.createElement('ul');
  (cr.readiness_reasons || []).forEach((r) => {
    const li = document.createElement('li');
    li.textContent = `${r.category} (${r.points}/${r.max_points}): ${r.reason}`;
    ulR.append(li);
  });
  rd.append(scoreH, ulR);

  // 2. Weak answers & better phrasing
  const wk = $('report-weak');
  wk.replaceChildren();
  const wkH = document.createElement('h4');
  wkH.textContent = `Weak or incomplete answers (${(cr.weak_answers || []).length})`;
  wk.append(wkH);
  if (!cr.weak_answers?.length) {
    const okP = document.createElement('p');
    okP.className = 'hint';
    okP.textContent = 'No weak answers recorded in this attempt.';
    wk.append(okP);
  } else {
    cr.weak_answers.forEach((w) => {
      const box = document.createElement('div');
      box.className = 'transcript-item';
      const title = document.createElement('strong');
      title.textContent = `${w.shark} (${w.section}) · ${w.verdict.toUpperCase()}`;
      const qP = document.createElement('div');
      qP.textContent = `Question: ${w.question}`;
      const evP = document.createElement('div');
      evP.className = 'hint';
      evP.textContent = `Evidence: ${w.evidence}`;
      const betP = document.createElement('div');
      betP.style.marginTop = '.3rem';
      betP.textContent = `Better phrasing: ${w.better_answer}`;
      box.append(title, qP, evP, betP);
      wk.append(box);
    });
  }

  // 3. Security summary card
  const sec = $('report-security');
  sec.replaceChildren();
  const secH = document.createElement('h4');
  secH.textContent = 'Security summary';
  const ss = cr.security_summary || {};
  const secList = document.createElement('ul');
  [
    `Redacted secrets in repo: ${ss.redacted_secrets_count ?? 0}`,
    `Risky side-effect GET routes: ${(ss.risky_get_routes || []).length}`,
    `Unresolved router prefixes: ${ss.unresolved_prefix_routes_count ?? 0}`,
    `Deployed vs repo commit: ${ss.commit_match || 'untested'}`,
    `Security shark doubts raised: ${(ss.security_shark_doubts || []).length}`,
  ].forEach((txt) => {
    const li = document.createElement('li');
    li.textContent = txt;
    secList.append(li);
  });
  sec.append(secH, secList);

  // 4. Actionable roadmap
  const rm = $('report-roadmap');
  rm.replaceChildren();
  const rmH = document.createElement('h4');
  rmH.textContent = 'Actionable roadmap';
  const rmOl = document.createElement('ol');
  (cr.roadmap || []).forEach((step) => {
    const li = document.createElement('li');
    li.textContent = step;
    rmOl.append(li);
  });
  rm.append(rmH, rmOl);

  // 5. Private client-side delivery coaching (NEVER sent to server or shared!)
  const del = $('report-delivery');
  del.replaceChildren();
  const delH = document.createElement('h4');
  delH.textContent = 'Delivery coaching (private — visible only to you)';
  const allText = (p.pitch_history || []).map((t) => t.text).join(' ') + ' ' + $('text').value;
  const textStats = analyzeDeliveryText(allText);
  const audioStats = pauseTracker.getStats();
  const gazeStats = gazeTracker.totalSamples > 0 ? gazeTracker.getStats() : null;
  const notes = buildPrivateDeliveryNotes({ audioStats, textStats, gazeStats, spokenWords });
  const delUl = document.createElement('ul');
  [
    `Acoustic long pauses (>3s silence): ${notes.longPauses}`,
    `Filler words (EN/HI/MR): ${notes.fillerCount}`,
    `Speaking pace: ${notes.paceNote}`,
    `Deliberate restarts (stuttering never scored): ${notes.restartCount}`,
    gazeStats
      ? `Looking away episodes (MediaPipe): ${notes.lookingAwayCount} (${notes.lookingAwaySeconds}s · on-camera ${notes.eyeContactPercent}%)`
      : 'Looking away (MediaPipe): camera not enabled',
  ].forEach((txt) => {
    const li = document.createElement('li');
    li.textContent = txt;
    delUl.append(li);
  });
  const pol = document.createElement('p');
  pol.className = 'hint';
  pol.textContent = notes.policyNote;
  del.append(delH, delUl, pol);

  // 6. Progress across attempts
  const pr = $('report-progress');
  pr.replaceChildren();
  const prH = document.createElement('h4');
  prH.textContent = 'Progress across attempts';
  const tbl = document.createElement('table');
  tbl.style.width = '100%';
  tbl.style.borderCollapse = 'collapse';
  const thead = document.createElement('thead');
  const htr = document.createElement('tr');
  ['Attempt', 'Visitor', 'Language', 'Score', 'Change', 'Strong Answers'].forEach((col) => {
    const th = document.createElement('th');
    th.scope = 'col';
    th.style.textAlign = 'left';
    th.style.padding = '.35rem';
    th.textContent = col;
    htr.append(th);
  });
  thead.append(htr);
  const tbody = document.createElement('tbody');
  (cr.attempt_progress || []).forEach((a) => {
    const tr = document.createElement('tr');
    const deltaStr = a.delta === null || a.delta === undefined ? '—' : (a.delta >= 0 ? `+${a.delta}` : String(a.delta));
    [
      `#${a.attempt_number}${a.is_active ? ' (current)' : ''}`,
      a.visitor,
      a.language,
      a.readiness_score !== null && a.readiness_score !== undefined ? `${a.readiness_score}/100` : '—',
      deltaStr,
      `${a.strong_answers}/${a.questions_count}`,
    ].forEach((val) => {
      const td = document.createElement('td');
      td.style.padding = '.35rem';
      td.textContent = val;
      tr.append(td);
    });
    tbody.append(tr);
  });
  tbl.append(thead, tbody);
  pr.append(prH, tbl);
}

$('rep').addEventListener('click', async () => {
  if (!projectId) return;
  await withLoading($('rep'), 'Loading report…', async () => {
    const p = await api(`/api/projects/${projectId}/report`);
    renderProject(p);
    renderStructuredReport(p);
  });
});

$('save-attempt-btn').addEventListener('click', async () => {
  if (!projectId) return;
  await withLoading($('save-attempt-btn'), 'Saving score…', async () => {
    const p = await api(`/api/projects/${projectId}/finalize-attempt`, { method: 'POST' });
    renderProject(p);
    renderStructuredReport(p);
    await loadProjectsList();
    setStatus(`Attempt readiness score saved (${p.coaching_report.readiness_score}/100).`, false);
  });
});

$('retry-weak-btn').addEventListener('click', async () => {
  if (!projectId) return;
  await withLoading($('retry-weak-btn'), 'Starting retry attempt…', async () => {
    const res = await api(`/api/projects/${projectId}/retry-weak`, {
      method: 'POST',
      body: { visitor: $('visitor').value, language: $('lang').value },
    });
    renderProject(res.project);
    renderStructuredReport({ ...res.project, coaching_report: res.coaching_report });
    $('section').value = res.next_section;
    currentSection = res.next_section;
    $('active-section-label').textContent = currentSection;
    $('text').value = '';
    $('text').focus();
    renderActiveQuestion(null);
    setStatus(`New attempt started! Focus on weak section(s): ${res.weak_sections.join(', ')}.`, false);
  });
});

$('apk-form')?.addEventListener('submit', async (e) => {
  e.preventDefault();
  if (!projectId) return;
  const file = $('apk-file')?.files?.[0];
  if (!file) {
    showError('Select an .apk file to inspect.');
    return;
  }
  await withLoading($('apk-submit'), 'Inspecting APK…', async () => {
    const form = new FormData();
    form.append('apk', file, file.name);
    form.append('run_appium', String(Boolean($('apk-run-appium')?.checked)));
    const headers = csrfToken ? { 'X-CSRF-Token': csrfToken } : {};
    const res = await fetch(`/api/projects/${projectId}/android/inspect`, {
      method: 'POST',
      headers,
      credentials: 'same-origin',
      body: form,
    });
    const data = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
    if (!res.ok) throw new Error(data.detail || `APK inspection failed (${res.status})`);
    const st = data.static_analysis;
    $('apk-result').textContent =
      `Package: ${st.package_name} · Activities: ${st.activities.length} · ` +
      `Sensitive permissions: ${st.sensitive_permissions.join(', ') || 'none'}` +
      (data.appium ? ` · Appium: ${data.appium.status}` : ' · Appium: not run');
    setStatus(`Inspected Android APK ${st.package_name} statically (never executed on host).`, false);
  });
});

bootstrapAuth();
