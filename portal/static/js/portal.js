document.addEventListener('DOMContentLoaded', () => {
  const toggle = document.querySelector('.learning-toggle');
  if (!toggle) return;
  const sections = document.getElementById(toggle.getAttribute('aria-controls'));
  const mobile = window.matchMedia('(max-width: 760px)');

  function setExpanded(expanded) {
    toggle.setAttribute('aria-expanded', String(expanded));
    sections.hidden = !expanded;
  }

  function syncLayout() {
    toggle.hidden = !mobile.matches;
    setExpanded(!mobile.matches);
  }

  toggle.addEventListener('click', () => {
    setExpanded(toggle.getAttribute('aria-expanded') !== 'true');
  });
  mobile.addEventListener('change', () => {
    // Keep keyboard focus visible when switching between layouts.
    if (mobile.matches && sections.contains(document.activeElement)) {
      toggle.hidden = false;
      toggle.focus();
    }
    if (!mobile.matches && document.activeElement === toggle) {
      setExpanded(true);
      sections.querySelector('a')?.focus();
    }
    syncLayout();
  });
  syncLayout();
});

document.querySelectorAll('[data-sort]').forEach(list => {
  let dragging;
  let busy = false;
  const cards = () => Array.from(list.children).filter(el => el.dataset.sectionId);
  async function move(card, target) {
    const before = cards();
    if (busy || !target || target === card || !before.includes(target)) return;
    busy = true;
    if (before.indexOf(card) < before.indexOf(target)) target.after(card);
    else target.before(card);
    const body = new FormData();
    body.append('csrfmiddlewaretoken', document.querySelector('[name=csrfmiddlewaretoken]').value);
    body.append('group', list.dataset.sort);
    cards().forEach(el => body.append('ids', el.dataset.sectionId));
    try {
      const response = await fetch('/api/section/order/', { method: 'POST', body });
      if (!(await response.json()).ok) throw new Error();
    } catch {
      list.append(...before);
      alert('Не удалось сохранить порядок. Обновите страницу и повторите попытку.');
    } finally {
      busy = false;
    }
  }
  list.addEventListener('click', e => {
    const button = e.target.closest('[data-step]');
    if (!button) return;
    const card = button.closest('[data-section-id]');
    move(card, Number(button.dataset.step) < 0 ? card.previousElementSibling : card.nextElementSibling);
  });
  list.addEventListener('dragstart', e => {
    if (!e.target.matches('.move-tools span') || busy) return;
    dragging = e.target.closest('[data-section-id]');
    e.dataTransfer.setData('text/plain', dragging.dataset.sectionId);
    e.dataTransfer.effectAllowed = 'move';
    e.dataTransfer.setDragImage(dragging, 24, 20);
  });
  list.addEventListener('dragover', e => { if (dragging) e.preventDefault(); });
  list.addEventListener('drop', e => {
    if (!dragging) return;
    e.preventDefault();
    move(dragging, e.target.closest('[data-section-id]'));
  });
  list.addEventListener('dragend', () => { dragging = null; });
});

document.querySelectorAll('.section-toggle').forEach(button => {
  const panel = document.getElementById(button.getAttribute('aria-controls'));
  const key = 'portal:expanded:' + location.pathname + ':' + panel.id;
  function expand(open) {
    panel.hidden = !open;
    button.setAttribute('aria-expanded', String(open));
  }
  let initial = false;
  try { initial = sessionStorage.getItem(key) === 'true'; } catch {}
  expand(initial);
  button.addEventListener('click', () => {
    expand(panel.hidden);
    try { sessionStorage.setItem(key, String(!panel.hidden)); } catch {}
  });
});
