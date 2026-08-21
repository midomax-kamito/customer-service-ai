/**
 * The widget's stylesheet, injected once.
 *
 * Every class is prefixed `csai-` and every rule is scoped under `.csai-root`,
 * so nothing here can reach a shop's own markup and nothing of theirs cascades
 * in. No reset, no `*` selector, no styling of bare element names — those are
 * the three ways an embedded widget breaks the page it is embedded in.
 *
 * Colours live here rather than in config on purpose: they are presentation, not
 * a business rule. `--csai-accent` is exposed as a CSS variable so a shop can
 * retint the widget from their own stylesheet without a rebuild.
 */

const STYLE_ID = "csai-widget-styles";

export const CSS = `
.csai-root {
  --csai-accent: #0f766e;
  --csai-accent-text: #ffffff;
  --csai-surface: #ffffff;
  --csai-text: #1f2937;
  --csai-muted: #6b7280;
  --csai-line: #e5e7eb;
  --csai-bubble-user: #0f766e;
  --csai-bubble-bot: #f3f4f6;
  position: fixed; right: 20px; bottom: 20px; z-index: 2147483000;
  font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  font-size: 15px; line-height: 1.5; color: var(--csai-text);
}
.csai-launcher {
  width: 56px; height: 56px; border-radius: 50%; border: 0; cursor: pointer;
  background: var(--csai-accent); color: var(--csai-accent-text);
  box-shadow: 0 6px 20px rgba(0,0,0,.18); font-size: 24px; line-height: 1;
  display: flex; align-items: center; justify-content: center;
}
.csai-launcher:focus-visible { outline: 3px solid var(--csai-accent); outline-offset: 3px; }
.csai-panel {
  display: none; flex-direction: column; width: 360px; height: 520px;
  max-width: calc(100vw - 32px); max-height: calc(100vh - 96px);
  background: var(--csai-surface); border: 1px solid var(--csai-line);
  border-radius: 14px; overflow: hidden; box-shadow: 0 12px 40px rgba(0,0,0,.2);
}
.csai-root[data-open="true"] .csai-panel { display: flex; }
.csai-root[data-open="true"] .csai-launcher { display: none; }
.csai-header {
  display: flex; align-items: center; justify-content: space-between;
  padding: 12px 14px; background: var(--csai-accent); color: var(--csai-accent-text);
}
.csai-title { font-weight: 600; }
.csai-close {
  border: 0; background: transparent; color: inherit; cursor: pointer;
  font-size: 20px; line-height: 1; padding: 4px 6px;
}
.csai-log { flex: 1; overflow-y: auto; padding: 14px; display: flex; flex-direction: column; gap: 10px; }
.csai-msg { max-width: 82%; padding: 9px 12px; border-radius: 12px; white-space: pre-wrap; word-break: break-word; }
.csai-msg-user { align-self: flex-end; background: var(--csai-bubble-user); color: #fff; }
.csai-msg-bot { align-self: flex-start; background: var(--csai-bubble-bot); }
.csai-note { align-self: center; color: var(--csai-muted); font-size: 13px; text-align: center; }
.csai-qr { align-self: flex-start; border: 1px solid var(--csai-line); border-radius: 12px; padding: 10px; }
.csai-qr img { display: block; width: 200px; height: auto; }
.csai-qr-code { font-weight: 600; margin-bottom: 6px; }
.csai-qr-hint { color: var(--csai-muted); font-size: 13px; margin-top: 6px; }
.csai-tools { align-self: flex-start; color: var(--csai-muted); font-size: 12px; }
.csai-form { display: flex; gap: 8px; padding: 10px; border-top: 1px solid var(--csai-line); }
.csai-input {
  flex: 1; border: 1px solid var(--csai-line); border-radius: 10px;
  padding: 9px 11px; font: inherit; color: inherit; min-width: 0;
}
.csai-input:focus-visible { outline: 2px solid var(--csai-accent); outline-offset: 0; }
.csai-send {
  border: 0; border-radius: 10px; padding: 0 16px; cursor: pointer;
  background: var(--csai-accent); color: var(--csai-accent-text); font: inherit; font-weight: 600;
}
.csai-send[disabled] { opacity: .5; cursor: default; }
.csai-contact { padding: 10px; border-top: 1px solid var(--csai-line); background: #fffbeb; }
.csai-contact-label { font-size: 13px; margin-bottom: 6px; display: block; }
.csai-contact-row { display: flex; gap: 8px; }
@media (max-width: 420px) {
  .csai-root { right: 12px; bottom: 12px; }
  .csai-panel { width: calc(100vw - 24px); height: calc(100vh - 90px); }
}
`;

export function injectStyles(doc: Document): void {
  if (doc.getElementById(STYLE_ID)) return;
  const style = doc.createElement("style");
  style.id = STYLE_ID;
  style.textContent = CSS;
  doc.head.appendChild(style);
}
