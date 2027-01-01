function switchMainTab(tabName) {
  const isUsers = tabName === 'users';
  document.getElementById('tabCatalog').classList.toggle('hidden', isUsers);
  document.getElementById('tabUsers').classList.toggle('hidden', !isUsers);
  document.getElementById('tabBtnCatalog').style.background = isUsers ? '#475569' : '#1d4ed8';
  document.getElementById('tabBtnUsers').style.background = isUsers ? '#1d4ed8' : '#475569';
  if (isUsers) loadUsersList();
}

function openChangePwModal() {
  document.getElementById('curPwInput').value = '';
  document.getElementById('newPwInput').value = '';
  document.getElementById('confirmPwInput').value = '';
  const msg = document.getElementById('changePwMsg');
  msg.style.display = 'none';
  document.getElementById('changePwModal').style.display = 'flex';
}

function closeChangePwModal() {
  document.getElementById('changePwModal').style.display = 'none';
}

async function submitChangePassword() {
  const curPw = document.getElementById('curPwInput').value;
  const newPw = document.getElementById('newPwInput').value;
  const confPw = document.getElementById('confirmPwInput').value;
  const msg = document.getElementById('changePwMsg');

  if (!curPw || !newPw) {
    msg.textContent = 'Please fill in all password fields.';
    msg.style.display = 'block';
    return;
  }
  if (newPw !== confPw) {
    msg.textContent = 'New password and confirmation do not match.';
    msg.style.display = 'block';
    return;
  }

  const res = await fetch('/stamp-api/change-password', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ current_password: curPw, new_password: newPw }),
  });
  const data = await res.json();
  if (!res.ok) {
    msg.textContent = data.error || 'Failed to update password.';
    msg.style.display = 'block';
    return;
  }
  closeChangePwModal();
  alert('Your password has been updated successfully!');
}

async function loadUsersList() {
  const res = await fetch('/stamp-api/users', { cache: 'no-store' });
  if (!res.ok) return;
  const users = await res.json();
  document.getElementById('usersTableWrap').innerHTML = `
    <table>
      <thead>
        <tr><th>ID</th><th>Username</th><th>Display Name</th><th>Role</th><th>Reset Password</th><th>Actions</th></tr>
      </thead>
      <tbody>
        ${users.map(u => `
          <tr>
            <td>#${u.user_id}</td>
            <td><strong>${u.username}</strong></td>
            <td>${u.display_name}</td>
            <td><span class="role-pill ${u.role === 'admin' ? 'role-admin' : 'role-viewer'}">${u.role}</span></td>
            <td>
              <div style="display:flex;gap:6px;align-items:center;">
                <input type="password" id="reset_pw_${u.username}" placeholder="New password" style="width:150px;">
                <button class="btn-sm" onclick="adminResetUserPw('${u.username}')">Reset</button>
              </div>
            </td>
            <td>
              ${u.username === 'admin' ? '<small style="color:var(--muted);">Primary Admin</small>' :
                `<button class="btn-sm btn-del" onclick="deleteUserAccount('${u.username}')">Delete</button>`}
            </td>
          </tr>
        `).join('')}
      </tbody>
    </table>`;
}

async function createNewUser() {
  const username = document.getElementById('newUserLogin').value.trim();
  const display_name = document.getElementById('newUserDisplay').value.trim();
  const role = document.getElementById('newUserRole').value;
  const password = document.getElementById('newUserPass').value;

  const res = await fetch('/stamp-api/users', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, display_name, role, password }),
  });
  const data = await res.json();
  if (!res.ok) return alert(data.error || 'Failed to create user');

  document.getElementById('newUserLogin').value = '';
  document.getElementById('newUserDisplay').value = '';
  document.getElementById('newUserPass').value = '';
  alert(`User '${username}' (${role}) created!`);
  loadUsersList();
}

async function adminResetUserPw(username) {
  const input = document.getElementById(`reset_pw_${username}`);
  const new_password = input ? input.value : '';
  if (!new_password || new_password.length < 6) {
    return alert('Enter a new password of at least 6 characters.');
  }
  const res = await fetch(`/stamp-api/users/${encodeURIComponent(username)}/reset-password`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ new_password }),
  });
  const data = await res.json();
  if (!res.ok) return alert(data.error || 'Failed to reset password');
  input.value = '';
  alert(`Password reset for '${username}'!`);
}

async function deleteUserAccount(username) {
  if (!confirm(`Delete user '${username}'?`)) return;
  const res = await fetch(`/stamp-api/users/${encodeURIComponent(username)}`, { method: 'DELETE' });
  const data = await res.json();
  if (!res.ok) return alert(data.error || 'Failed to delete user');
  loadUsersList();
}
