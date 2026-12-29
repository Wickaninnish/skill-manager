// Keep full navigation and all tour panels available without JavaScript.
const menu = document.querySelector('#menu');
const links = document.querySelector('#links');
const language = document.querySelector('.language');

function setMenu(open) {
  menu.setAttribute('aria-expanded', String(open));
  links.classList.toggle('open', open);
}

menu.hidden = false;
document.querySelector('.mast').classList.add('compact');
menu.addEventListener('click', () => {
  const open = !links.classList.contains('open');
  setMenu(open);
  if (open) links.querySelector('a').focus({preventScroll: true});
});
document.addEventListener('click', event => {
  if (!menu.contains(event.target)) setMenu(false);
});
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && links.classList.contains('open')) {
    setMenu(false);
    menu.focus();
  }
});
document.querySelector('.mast').addEventListener('focusout', event => {
  if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) setMenu(false);
});

const tabs = [...document.querySelectorAll('[role=tab]')];
const panels = tabs.map(tab => document.getElementById(tab.getAttribute('aria-controls')));
const zoom = document.querySelector('.zoom');

function select(index) {
  tabs.forEach((tab, i) => {
    tab.setAttribute('aria-selected', String(i === index));
    tab.tabIndex = i === index ? 0 : -1;
    panels[i].hidden = i !== index;
  });
}
function choosePanel(index) {
  select(index);
  const id = panels[index].id;
  language.hash = id;
  history.replaceState(history.state, '', '#' + id);
}
if (tabs.length) {
  tabs.forEach((tab, i) => {
    panels[i].setAttribute('role', 'tabpanel');
    panels[i].setAttribute('aria-labelledby', tab.id);
    tab.addEventListener('click', () => choosePanel(i));
    tab.addEventListener('keydown', event => {
      const next = {ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: tabs.length - 1}[event.key];
      if (next === undefined) return;
      event.preventDefault();
      const index = (next + tabs.length) % tabs.length;
      choosePanel(index);
      tabs[index].focus();
    });
  });
  select(0);
  document.querySelector('.tabs').hidden = false;
  zoom.hidden = false;
  zoom.addEventListener('click', () => panels.find(p => !p.hidden).querySelector('a').click());
}

const preview = document.querySelector('#lightbox');
if (typeof preview.showModal === 'function') {
  const img = preview.querySelector('img');
  document.querySelectorAll('[data-preview]').forEach(link => {
    link.setAttribute('aria-haspopup', 'dialog');
    link.addEventListener('click', event => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      preview.querySelector('#preview-label').textContent = link.dataset.preview;
      preview.querySelector('a').href = img.src = link.href;
      img.alt = link.querySelector('img').alt;
      preview.showModal();
      preview.querySelector('.lightbody').scrollTo(0, 0);
    });
  });
  preview.querySelector('button').addEventListener('click', () => preview.close());
  preview.addEventListener('click', event => {
    if (event.target === preview) preview.close();
  });
}

function syncHash() {
  const id = location.hash.slice(1);
  const index = panels.findIndex(panel => panel.id === id);
  if (index >= 0) {
    select(index);
    document.querySelector('#tour').scrollIntoView();
  }
  language.hash = ['tour', 'start', 'faq', 'evidence', 'workflow', 'personal', 'project', 'improve', 'results', 'sharing'].includes(id) || index >= 0 ? id : '';
}
syncHash();
window.addEventListener('hashchange', syncHash);
