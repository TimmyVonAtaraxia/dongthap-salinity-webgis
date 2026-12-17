// "Hướng dẫn" button that opens one plain-language dialog.
import { HELP } from '../content/help-vi.js';

let dialog;

function buildContent(section, doc) {
  const nodes = [];
  if (section.lead) {
    const lead = doc.createElement('p');
    lead.className = 'help-lead';
    lead.textContent = section.lead;
    nodes.push(lead);
  }
  if (Array.isArray(section.steps)) {
    const list = doc.createElement('ol');
    list.className = 'help-steps';
    for (const step of section.steps) {
      const li = doc.createElement('li');
      li.className = 'help-step-card';
      const art = doc.createElement('div');
      art.className = 'help-step-art';
      art.innerHTML = step.svg || '';
      const head = doc.createElement('strong');
      head.textContent = `${step.number}. ${step.title}`;
      const desc = doc.createElement('p');
      desc.textContent = step.text;
      li.append(art, head, desc);
      list.append(li);
    }
    nodes.push(list);
  }
  if (Array.isArray(section.legend)) {
    const legend = doc.createElement('ul');
    legend.className = 'help-legend';
    for (const [level, label] of section.legend) {
      const li = doc.createElement('li');
      li.className = `level-${level}`;
      li.textContent = label;
      legend.append(li);
    }
    nodes.push(legend);
  }
  if (section.note) {
    const note = doc.createElement('p');
    note.className = 'help-note';
    note.textContent = section.note;
    nodes.push(note);
  }
  for (const text of section.body || []) {
    const p = doc.createElement('p');
    p.textContent = text;
    nodes.push(p);
  }
  return nodes;
}

function openHelp(sectionId, doc) {
  if (!dialog || !dialog.isConnected) {
    dialog = doc.createElement('dialog');
    dialog.className = 'help-dialog';
    doc.body.append(dialog);
  }
  const section = HELP[sectionId];
  const heading = doc.createElement('h2');
  heading.textContent = section.title;
  const close = doc.createElement('button');
  close.type = 'button';
  close.className = 'help-close-btn';
  close.textContent = 'Đóng';
  close.addEventListener('click', () => dialog.close());
  dialog.replaceChildren(heading, ...buildContent(section, doc), close);
  dialog.showModal();
}

export function guideButton(sectionId, doc = document) {
  const button = doc.createElement('button');
  button.type = 'button';
  button.className = 'secondary';
  button.textContent = 'Hướng dẫn';
  button.addEventListener('click', () => openHelp(sectionId, doc));
  return button;
}

export function guideIconButton(sectionId, label = 'Hướng dẫn', doc = document) {
  const button = doc.createElement('button');
  button.type = 'button';
  button.className = 'help-icon-btn';
  button.setAttribute('aria-label', 'Mở hướng dẫn sử dụng cho người dân');
  button.title = 'Xem hướng dẫn nhanh (3 bước)';
  button.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9.5" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M9.6 9.4a2.6 2.6 0 0 1 5 .8c0 1.7-2.4 2.1-2.4 3.8" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/><circle cx="12.1" cy="17.2" r="1.1" fill="currentColor"/></svg>';
  const span = doc.createElement('span');
  span.textContent = label;
  button.append(span);
  button.addEventListener('click', () => openHelp(sectionId, doc));
  return button;
}
