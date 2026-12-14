/**
 * Puts `text` on the clipboard, and says if it worked. The browser gives the clipboard only to a secure page
 * (https or localhost); elsewhere, such as a station opened by its network address over http, the older copy
 * command copies it from a hidden text area.
 */
export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const focused = document.activeElement;
    const area = document.createElement('textarea');
    area.value = text;
    area.readOnly = true;
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.append(area);
    area.select();
    // execCommand is deprecated, but it is the only copy left when the clipboard API is refused.
    const copied = document.execCommand('copy');
    area.remove();
    if (focused instanceof HTMLElement) focused.focus();
    return copied;
  }
}
