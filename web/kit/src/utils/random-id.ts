/** A random id of 32 hex digits. `crypto.randomUUID()` throws at plain http addresses; this does not. */
export function randomId(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, '0')).join('');
}
