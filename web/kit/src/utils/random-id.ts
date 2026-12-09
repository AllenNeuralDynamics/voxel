/** Generate 32 lowercase hex digits. Uses getRandomValues so edit IDs also work on plain HTTP instrument hosts. */
export function randomId(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, '0')).join('');
}
