/**
 * Entry point. Reads its configuration off its own `<script>` tag:
 *
 *   <script src="https://shop.example.vn/widget/widget.js"
 *           data-api="https://shop.example.vn"
 *           data-title="Shop ABC"></script>
 *
 * `data-api` defaults to the origin the script was served from, which is the
 * reference deployment (Caddy serves the bundle and the API from one host, so
 * CORS never enters the picture).
 *
 * What this file deliberately does NOT contain: any threshold, any price, any
 * canned sales line, any URL of a secret. The only strings are UI chrome. That
 * is checked by a grep in the phase's success criteria — the bundle is public,
 * so anything in it is published.
 */

import { WidgetApi } from "./api";
import { injectStyles } from "./styles";
import { buildWidget } from "./ui";
import { Widget } from "./widget";

const DEFAULT_TITLE = "Chat với shop";

function scriptElement(): HTMLScriptElement | null {
  return (
    (document.currentScript as HTMLScriptElement | null) ??
    document.querySelector<HTMLScriptElement>('script[src*="widget.js"]')
  );
}

function resolveBaseUrl(tag: HTMLScriptElement | null): string {
  const explicit = tag?.dataset.api;
  if (explicit) return explicit;
  if (tag?.src) return new URL(tag.src).origin;
  return window.location.origin;
}

function boot() {
  const tag = scriptElement();
  injectStyles(document);
  const ui = buildWidget(tag?.dataset.title || DEFAULT_TITLE);
  new Widget(new WidgetApi(resolveBaseUrl(tag)), ui);
}

// `defer`/`async` script tags can run before the body exists.
if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", boot, { once: true });
} else {
  boot();
}
