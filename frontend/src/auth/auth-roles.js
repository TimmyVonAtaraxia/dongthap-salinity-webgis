export const ROLE_PUBLIC = 'PUBLIC';
export const ROLE_FIELD_STAFF = 'FIELD_STAFF';
export const ROLE_INSPECTOR = 'INSPECTOR';

// Guests get Quan trắc and Hồ sơ cống (lookup and reference check); staff keep full workspace access.
export function roleCanViewSection(role = ROLE_PUBLIC, section) {
  return role !== ROLE_PUBLIC || section === 'observations' || section === 'gates';
}
