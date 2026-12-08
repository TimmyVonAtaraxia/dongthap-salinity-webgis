export const ROLE_PUBLIC = 'PUBLIC';
export const ROLE_FIELD_STAFF = 'FIELD_STAFF';
export const ROLE_INSPECTOR = 'INSPECTOR';

// Public navigation follows the owner's latest three-screen scope. Source rights stay server-side.
export function roleCanViewSection(role = ROLE_PUBLIC, section) {
  return role !== ROLE_PUBLIC || ['overview', 'observations', 'tien-analysis', 'data-explorer', 'gates'].includes(section);
}
