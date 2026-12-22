export const EC_UNIT_FACTORS_TO_MS_PER_M = Object.freeze({ 'g/L': 1 / 0.0064, 'µS/cm': .1, 'dS/m': 100, 'mS/cm': 100, 'mS/m': 1 });

export function convertEcToMsPerM(value, unit) {
  const number = Number(value);
  return value !== '' && Number.isFinite(number) && number >= 0 && Object.hasOwn(EC_UNIT_FACTORS_TO_MS_PER_M, unit)
    ? number * EC_UNIT_FACTORS_TO_MS_PER_M[unit] : null;
}

export function convertMsPerMToSalinity(ecMsM) {
  const number = Number(ecMsM);
  return ecMsM !== '' && ecMsM !== null && Number.isFinite(number) && number >= 0 ? number * 0.0064 : null;
}
