const accountForm = document.getElementById('create-accounts');
const accountFields = document.getElementById('account-fields');
const accountRows = document.getElementById('account-rows');
const blankRow = accountRows.firstElementChild.cloneNode(true);
const addAccount = document.getElementById('add-account-row');
const accountError = document.getElementById('account-error');
const accountResult = document.getElementById('account-result');
const resultMessage = document.getElementById('account-result-message');
const downloadAccounts = document.getElementById('download-accounts');
const createMore = document.getElementById('create-more-accounts');
const accountLimit = Number(accountForm.dataset.limit);

function showAccountError(element, message = '') {
  element.textContent = message;
  element.hidden = !message;
}

function updateAccountRows() {
  const count = accountRows.children.length;
  addAccount.disabled = count >= accountLimit;
  accountRows.querySelectorAll('[data-remove-account]').forEach(button => {
    button.hidden = count === 1;
  });
}

addAccount.addEventListener('click', () => {
  if (accountRows.children.length >= accountLimit) return;
  const row = blankRow.cloneNode(true);
  accountRows.append(row);
  updateAccountRows();
  row.querySelector('input').focus();
});

accountRows.addEventListener('click', event => {
  const row = event.target.closest('[data-account-row]');
  if (event.target.matches('[data-remove-account]') && accountRows.children.length > 1) {
    row.remove();
    updateAccountRows();
    addAccount.focus();
  }
  if (event.target.matches('[data-generate-password]')) {
    const bytes = crypto.getRandomValues(new Uint8Array(18));
    const password = row.querySelector('[name=password]');
    password.value = btoa(String.fromCharCode(...bytes)).replaceAll('+', '-').replaceAll('/', '_');
    password.focus();
    password.select();
  }
});

accountForm.addEventListener('submit', async event => {
  event.preventDefault();
  if (accountFields.disabled) return;
  showAccountError(accountError);
  const rows = [...accountRows.children];
  const rowErrors = rows.map(row => row.querySelector('[data-row-error]'));
  rowErrors.forEach(element => showAccountError(element));
  const body = new FormData(accountForm);
  accountFields.disabled = true;
  try {
    const response = await fetch(accountForm.action, { method: 'POST', body, cache: 'no-store' });
    const contentType = response.headers.get('Content-Type') || '';
    if (response.redirected) {
      showAccountError(accountError, 'Сеанс завершён. Войдите в систему и повторите попытку.');
      return;
    }
    if (contentType.includes('application/json')) {
      const data = await response.json();
      showAccountError(accountError, data.error);
      for (const [number, messages] of Object.entries(data.rows || {})) {
        showAccountError(rowErrors[Number(number) - 1], messages.join(' '));
      }
      return;
    }
    if (!response.ok || !contentType.includes('spreadsheetml.sheet')) {
      throw new Error('Создание аккаунтов не подтверждено.');
    }
    const file = await response.blob();
    if (downloadAccounts.hasAttribute('href')) URL.revokeObjectURL(downloadAccounts.href);
    downloadAccounts.href = URL.createObjectURL(file);
    resultMessage.textContent = `Количество созданных аккаунтов — ${rows.length}.`;
    accountRows.replaceChildren(blankRow.cloneNode(true));
    updateAccountRows();
    accountForm.hidden = true;
    accountResult.hidden = false;
    createMore.hidden = false;
    downloadAccounts.focus();
  } catch {
    showAccountError(accountError, 'Не удалось получить подтверждение. Проверьте список пользователей перед повторной отправкой.');
  } finally {
    accountFields.disabled = false;
  }
});

createMore.addEventListener('click', () => {
  createMore.hidden = true;
  accountForm.hidden = false;
  accountRows.querySelector('input').focus();
});
