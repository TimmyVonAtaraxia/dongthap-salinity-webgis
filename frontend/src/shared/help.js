// "Hướng dẫn" button that opens one plain-language dialog.
import { HELP } from '../content/help-vi.js';

let dialog;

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
  close.textContent = 'Đóng';
  close.addEventListener('click', () => dialog.close());
  dialog.replaceChildren(heading, ...section.body.map(text => {
    const p = doc.createElement('p');
    p.textContent = text;
    return p;
  }), close);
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
