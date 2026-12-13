export const ROLE_PUBLIC = 'PUBLIC';
export const ROLE_FIELD_STAFF = 'FIELD_STAFF';
export const ROLE_INSPECTOR = 'INSPECTOR';

// Guests only land on Quan trắc (#observations); authenticated staff keep full workspace access.
export function roleCanViewSection(role = ROLE_PUBLIC, section) {
  return role !== ROLE_PUBLIC || section === 'observations';
}
