/** Round once for the UI, then compare the displayed whole minutes. */
export function displayMinutes(value: number) {
  return Math.max(1, Math.round(value))
}

export function minutes(value: number) {
  return displayMinutes(value) + ' min'
}

export function extraMinutes(value: number, baseline: number) {
  const extra = Math.max(0, displayMinutes(value) - displayMinutes(baseline))
  return extra ? '+' + extra + ' min' : 'Same time'
}
