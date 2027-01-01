let CURRENT_USER = null;

function applyRoleUI(user) {
  CURRENT_USER = user;
  document.getElementById('loginOverlay').classList.add('hidden');
  document.getElementById('appShell').classList.remove('hidden');
  document.getElementById('userGreeting').textContent = `Signed in as ${user.display_name} (${user.username})`;
  const badge = document.getElementById('userRoleBadge');
  badge.textContent = user.role === 'admin' ? 'Admin' : 'Read-Only Viewer';
  badge.className = 'role-pill ' + (user.role === 'admin' ? 'role-admin' : 'role-viewer');

  document.querySelectorAll('.admin-only').forEach(el => {
    if (user.role === 'admin') {
      el.classList.remove('hidden');
    } else {
      el.classList.add('hidden');
    }
  });
}

async function checkSession() {
  try {
    const res = await fetch('/stamp-api/me', { cache: 'no-store' });
    if (res.ok) {
      const data = await res.json();
      if (data.authenticated && data.user) {
        applyRoleUI(data.user);
        loadStats();
        loadAllStamps();
        if (data.user.role === 'admin') pollJobStatus();
        return;
      }
    }
  } catch (e) {}
  document.getElementById('loginOverlay').classList.remove('hidden');
  document.getElementById('appShell').classList.add('hidden');
}

async function submitLogin() {
  const username = document.getElementById('loginUser').value.trim();
  const password = document.getElementById('loginPass').value;
  const errBox = document.getElementById('loginError');
  errBox.style.display = 'none';
  if (!username || !password) {
    errBox.textContent = 'Please enter both username and password.';
    errBox.style.display = 'block';
    return;
  }
  const res = await fetch('/stamp-api/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  });
  const data = await res.json();
  if (!res.ok) {
    errBox.textContent = data.error || 'Invalid credentials.';
    errBox.style.display = 'block';
    return;
  }
  document.getElementById('loginPass').value = '';
  applyRoleUI(data.user);
  loadStats();
  loadAllStamps();
  if (data.user.role === 'admin') pollJobStatus();
}

async function logoutUser() {
  await fetch('/stamp-api/logout', { method: 'POST' });
  CURRENT_USER = null;
  document.getElementById('appShell').classList.add('hidden');
  document.getElementById('loginOverlay').classList.remove('hidden');
}

async function loadStats() {
  const res = await fetch('/stamp-api/stats', { cache: 'no-store' });
  const data = await res.json();
  let dupHtml = data.duplicate_groups.length === 0
    ? "<p>No duplicate scans in DB.</p>"
    : "<ul>" + data.duplicate_groups.map(d =>
        `<li><img class="thumb" src="${d.sample_image}" style="vertical-align:middle;margin-right:8px;">
         <strong>${d.title} (${d.country})</strong> — Fed <b>${d.total_fed}</b> times (<b>${d.duplicates} duplicate(s)</b>) at: ${d.locations}</li>`
      ).join('') + "</ul>";
  document.getElementById('statsCard').innerHTML = `
    <h3>Total Stock Value: ₹${Number(data.valuation.total_value_inr).toLocaleString('en-IN')} (${data.valuation.total_items} items)</h3>
    <strong>Duplicate Images in Stock:</strong> ${dupHtml}`;
}

let _pollTimer = null;

function _setUploadLocked(locked) {
  const btns = document.querySelectorAll('button[onclick="uploadPhoto()"]');
  btns.forEach(b => {
    b.disabled = locked;
    b.style.opacity = locked ? '0.55' : '1';
    b.style.cursor = locked ? 'not-allowed' : 'pointer';
    b.textContent = locked ? 'Background Job Running...' : 'Upload & Process Stamps';
  });
}

async function pollJobStatus() {
  try {
    const res = await fetch('/stamp-api/job-status', { cache: 'no-store' });
    if (!res.ok) return;
    const job = await res.json();
    const resultDiv = document.getElementById('uploadResult');

    if (job.running) {
      _setUploadLocked(true);
      const pct = job.total_pages > 0 ? Math.min(95, Math.round(((job.current_page - 1) / job.total_pages) * 100)) : 10;
      resultDiv.innerHTML = `
        <div style="padding:12px;background:#eff6ff;border:1px solid #93c5fd;border-radius:6px;margin-bottom:10px;">
          <strong>Background Job Active (Job #${job.job_id}):</strong> ${job.message}
          <br><small>Saved so far: <b>${job.saved_total}</b> | Skipped duplicates: <b>${job.skipped_total}</b> (Safe to refresh page — job continues in background)</small>
          <div style="background:#cbd5e1;height:10px;border-radius:5px;margin-top:6px;overflow:hidden;">
            <div style="background:#2563eb;width:${pct}%;height:100%;transition:width 0.4s;"></div>
          </div>
        </div>`;
      loadStats();
      loadAllStamps();
      if (!_pollTimer) {
        _pollTimer = setInterval(pollJobStatus, 3000);
      }
    } else {
      _setUploadLocked(false);
      if (_pollTimer) {
        clearInterval(_pollTimer);
        _pollTimer = null;
        resultDiv.innerHTML = `
          <div style="padding:10px;background:#dcfce7;border:1px solid #86efac;border-radius:6px;margin-bottom:10px;">
            <strong>Batch Complete!</strong> ${job.message}
          </div>`;
        loadStats();
        loadAllStamps();
      }
    }
  } catch (e) {
    console.warn("Job status poll error:", e);
  }
}

async function uploadPhoto() {
  const fileInput = document.getElementById('photoFile');
  const totalFiles = fileInput.files.length;
  if (!totalFiles) return alert("Pick one or more album page photos first!");

  const startPage = parseInt(document.getElementById('page').value || '1', 10);
  const fd = new FormData();
  for (let i = 0; i < totalFiles; i++) {
    fd.append('photos', fileInput.files.item(i));
  }
  fd.append('album_name', document.getElementById('album').value);
  fd.append('page_number', String(startPage));
  fd.append('country_name', document.getElementById('country').value);
  fd.append('title', document.getElementById('title').value);
  fd.append('item_type', document.getElementById('itemType').value);
  fd.append('cancellation_status', document.getElementById('cancelStatus').value);
  fd.append('gum_condition', document.getElementById('gumCond').value);
  fd.append('value_inr', document.getElementById('valInr').value);
  fd.append('themes', document.getElementById('themes').value);
  fd.append('scan_mode', document.getElementById('autoCrop').value);
  fd.append('skip_duplicates', document.getElementById('skipDups').checked ? 'true' : 'false');

  _setUploadLocked(true);
  const res = await fetch('/stamp-api/upload-batch', { method: 'POST', body: fd });
  const data = await res.json();
  if (!res.ok) {
    alert(data.error || "A background job is already running.");
    pollJobStatus();
    return;
  }

  document.getElementById('page').value = String(startPage + totalFiles);
  fileInput.value = '';
  pollJobStatus();
}

window.addEventListener('DOMContentLoaded', () => {
  checkSession();
});

function renderUploadedPreview(items) {
  if (!items.length) return '';
  return items.map(it => `
    <div style="display:flex;align-items:center;gap:10px;margin-bottom:8px;">
      <img class="thumb" src="${it.crop_image}">
      <div><small>[Pg ${it._pageNum}]</small> <strong>${it.country}</strong> — ${it.title} | Value: <b>₹${it.value_inr}</b>
        ${it.is_duplicate ? `<span class="badge dup">${it.skipped ? 'SKIPPED DUPLICATE' : 'DUPLICATE SAVED'} (${it.previous_copies_found} prior)</span>` : `<span class="badge ok">SAVED (#${it.copy_id})</span>`}
      </div>
    </div>`).join('');
}

async function saveRow(copyId) {
  const country = document.getElementById(`c_${copyId}`).value;
  const title = document.getElementById(`t_${copyId}`).value;
  const yr = document.getElementById(`y_${copyId}`).value;
  const val = document.getElementById(`v_${copyId}`).value;
  await fetch(`/stamp-api/update/${copyId}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ country_name: country, title: title, issue_year: yr, value_inr: val })
  });
  loadStats();
  alert(`Saved Copy #${copyId}`);
}

async function deleteRow(copyId) {
  if (!confirm(`Delete Copy #${copyId}?`)) return;
  await fetch(`/stamp-api/delete/${copyId}`, { method: 'DELETE' });
  loadStats();
  loadAllStamps();
}

async function loadAllStamps() {
  const res = await fetch('/stamp-api/all', { cache: 'no-store' });
  const rows = await res.json();
  if (!rows.length) {
    document.getElementById('allStampsList').innerHTML = "<p>No stamps loaded yet.</p>";
    return;
  }
  const isAdmin = CURRENT_USER && CURRENT_USER.role === 'admin';
  const actionTh = isAdmin ? '<th>Actions</th>' : '';
  document.getElementById('allStampsList').innerHTML = `<table>
    <thead><tr><th>#</th><th>Photo</th><th>Country</th><th>Title</th><th>Year</th><th>Album &amp; Page</th><th>Value (₹)</th>${actionTh}</tr></thead>
    <tbody>${rows.map(r => isAdmin ? `<tr>
      <td>#${r.copy_id}</td>
      <td><img class="thumb" src="${r.image_path || ''}"></td>
      <td><input id="c_${r.copy_id}" value="${r.country_name}" style="width:95px;"></td>
      <td><input id="t_${r.copy_id}" value="${r.title}" style="width:320px;"></td>
      <td><input type="number" id="y_${r.copy_id}" value="${r.issue_year || ''}" placeholder="Year" style="width:68px;"></td>
      <td>${r.album_name}<br>Pg ${r.page_number} (${r.row_slot})${r.source_filename ? `<br><small style="color:#64748b;font-size:11px;">📄 ${r.source_filename}</small>` : ""}</td>
      <td><input type="number" id="v_${r.copy_id}" value="${r.value_inr}" style="width:75px;"></td>
      <td>
        <button class="btn-sm" onclick="saveRow(${r.copy_id})">Save</button>
        <button class="btn-sm" style="background:#475569;" title="Rotate 90° Clockwise" onclick="rotateRow(${r.copy_id})">↻</button>
        <button class="btn-sm btn-del" onclick="deleteRow(${r.copy_id})">Del</button>
      </td>
    </tr>` : `<tr>
      <td>#${r.copy_id}</td>
      <td><img class="thumb" src="${r.image_path || ''}"></td>
      <td><strong>${r.country_name}</strong></td>
      <td>${r.title}<br><small style="color:#64748b;">${r.item_type || 'Single Stamp'}</small></td>
      <td>${r.issue_year || '—'}</td>
      <td>${r.album_name}<br>Pg ${r.page_number} (${r.row_slot})${r.source_filename ? `<br><small style="color:#64748b;font-size:11px;">📄 ${r.source_filename}</small>` : ""}</td>
      <td><strong>₹${Number(r.value_inr).toFixed(2)}</strong></td>
    </tr>`).join('')}</tbody></table>`;
}

async function searchByTheme() {
  const q = document.getElementById('searchTheme').value;
  const res = await fetch('/stamp-api/search?theme=' + encodeURIComponent(q));
  const data = await res.json();
  const summary = data.country_breakdown.map(c => `${c.count} from ${c.country}`).join(', ');
  renderMatches(`Found <strong>${data.total_matched}</strong> "${data.query_theme}" item(s)` + (summary ? ` (${summary})` : ''), data.items);
}

async function searchByImage() {
  const f = document.getElementById('queryPhoto');
  if (!f.files.length) return alert("Select a query photo first!");
  const fd = new FormData();
  fd.append('photo', f.files.item(0));
  const res = await fetch('/stamp-api/image-search', { method: 'POST', body: fd });
  const data = await res.json();
  const summary = data.country_breakdown.map(c => `${c.count} from ${c.country}`).join(', ');
  renderMatches(`Visual Match Found <strong>${data.total_matched}</strong> item(s)` + (summary ? ` (${summary})` : ''), data.matches);
}

function renderMatches(heading, rows) {
  if (!rows || !rows.length) { document.getElementById('searchResults').innerHTML = `<p>${heading}</p>`; return; }
  document.getElementById('searchResults').innerHTML = `<p>${heading}</p><table>
    <thead><tr><th>Photo</th><th>Country</th><th>Title &amp; Type</th><th>Status</th><th>Album &amp; Page</th></tr></thead>
    <tbody>${rows.map(r => `<tr>
      <td><img class="thumb" src="${r.image_path || ''}"></td>
      <td>${r.country_name}</td>
      <td>${r.title}<br><small>${r.item_type}</small></td>
      <td>${r.cancellation_status}</td>
      <td><strong>${r.album_name}</strong><br>Page ${r.page_number} (${r.row_slot})</td>
    </tr>`).join('')}</tbody></table>`;
}



async function bulkApply() {
  const c = document.getElementById('bulkCountry').value;
  const v = document.getElementById('bulkVal').value;
  await fetch('/stamp-api/bulk-update', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ country_name: c, value_inr: v })
  });
  loadStats();
  loadAllStamps();
}

// Click-to-zoom lightbox modal for inspecting stamp photos full-size
document.addEventListener('click', (e) => {
  if (e.target && e.target.classList.contains('thumb') && e.target.src) {
    let modal = document.getElementById('stampZoomModal');
    if (!modal) {
      modal = document.createElement('div');
      modal.id = 'stampZoomModal';
      modal.style.cssText = 'position:fixed;inset:0;background:rgba(15,23,42,0.85);display:flex;align-items:center;justify-content:center;z-index:9999;cursor:zoom-out;';
      modal.innerHTML = '<img id="stampZoomImg" style="max-width:90vw;max-height:88vh;border-radius:8px;box-shadow:0 20px 50px rgba(0,0,0,0.7);border:2px solid #fff;">';
      modal.onclick = () => { modal.style.display = 'none'; };
      document.body.appendChild(modal);
    }
    document.getElementById('stampZoomImg').src = e.target.src;
    modal.style.display = 'flex';
  }
});

async function bulkApply() {
  const country = document.getElementById('bulkCountry')?.value.trim() || '';
  const val = document.getElementById('bulkVal')?.value.trim() || '';
  if (!country && !val) return alert('Enter a Country or Value ₹ to apply to all rows.');
  if (!confirm('Apply these values to ALL stamps in the database?')) return;
  const payload = {};
  if (country) payload.country_name = country;
  if (val !== '') payload.value_inr = parseFloat(val);
  await fetch('/stamp-api/bulk-update', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload)
  });
  loadStats();
  loadAllStamps();
}


async function rotateRow(copyId) {
  const res = await fetch(`/stamp-api/rotate/${copyId}`, { method: 'POST' });
  if (res.ok) {
    loadAllStamps();
  } else {
    alert("Rotate failed");
  }
}
