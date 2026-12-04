import { ROLE_PUBLIC } from './auth-roles.js';

export function applyRoleVisibility(role = ROLE_PUBLIC) {
  for (const element of document.querySelectorAll('[data-visible-for-roles]')) {
    if (element.dataset.view || element === document.body) continue;  // screens are shown by navigation (view and role together); a role change must not reveal other screens
    element.hidden = !element.dataset.visibleForRoles.split(/\s+/).includes(role);
  }
}
