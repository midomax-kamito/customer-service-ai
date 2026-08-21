/**
 * The DOM. Built node by node, never from an HTML string.
 *
 * XSS rule for this file: message text reaches the page through `textContent`
 * and nothing else. There is no `innerHTML` anywhere, so a product description
 * or a knowledge base article that contains `<script>` is displayed as those
 * characters — which is what a customer should see.
 *
 * The one image the widget renders is the payment QR, and its URL is checked
 * against a host allow-list before it is assigned (see `isTrustedQrUrl`).
 */

import type { PaymentQr } from "./api";

export type WidgetHandles = {
  root: HTMLDivElement;
  log: HTMLDivElement;
  input: HTMLInputElement;
  send: HTMLButtonElement;
  form: HTMLFormElement;
  contact: HTMLDivElement;
  contactInput: HTMLInputElement;
  contactSend: HTMLButtonElement;
  launcher: HTMLButtonElement;
  close: HTMLButtonElement;
};

/**
 * A QR image is only rendered from a host the SERVER named on the session
 * response (`qr_image_hosts`, derived from the endpoint the payment module
 * actually builds URLs with). Nothing is compiled in: switching provider is a
 * backend change, and an empty list renders no image at all rather than
 * defaulting to trusting whatever arrived.
 */
export function isTrustedQrUrl(raw: string, allowedHosts: string[]): boolean {
  try {
    const url = new URL(raw);
    return url.protocol === "https:" && allowedHosts.includes(url.hostname);
  } catch {
    return false;
  }
}

function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export function buildWidget(title: string): WidgetHandles {
  const root = el("div", "csai-root");
  root.setAttribute("data-open", "false");

  const launcher = el("button", "csai-launcher", "💬");
  launcher.type = "button";
  launcher.setAttribute("aria-label", "Mở khung chat");

  const panel = el("div", "csai-panel");
  panel.setAttribute("role", "dialog");
  panel.setAttribute("aria-label", title);

  const header = el("div", "csai-header");
  header.appendChild(el("div", "csai-title", title));
  const close = el("button", "csai-close", "×");
  close.type = "button";
  close.setAttribute("aria-label", "Đóng khung chat");
  header.appendChild(close);

  const log = el("div", "csai-log");
  log.setAttribute("role", "log");
  log.setAttribute("aria-live", "polite");

  const form = el("form", "csai-form");
  const input = el("input", "csai-input");
  input.type = "text";
  input.placeholder = "Nhập tin nhắn…";
  input.setAttribute("aria-label", "Tin nhắn");
  input.autocomplete = "off";
  const send = el("button", "csai-send", "Gửi");
  send.type = "submit";
  form.append(input, send);

  const contact = el("div", "csai-contact");
  contact.style.display = "none";
  const contactLabel = el(
    "label",
    "csai-contact-label",
    "Để lại số điện thoại, nhân viên sẽ gọi lại giúp mình nha:",
  );
  const contactRow = el("div", "csai-contact-row");
  const contactInput = el("input", "csai-input");
  contactInput.type = "tel";
  contactInput.placeholder = "09xxxxxxxx";
  contactInput.setAttribute("aria-label", "Số điện thoại");
  const contactSend = el("button", "csai-send", "Gửi số");
  contactSend.type = "button";
  contactRow.append(contactInput, contactSend);
  contact.append(contactLabel, contactRow);

  panel.append(header, log, contact, form);
  root.append(launcher, panel);
  document.body.appendChild(root);

  return { root, log, input, send, form, contact, contactInput, contactSend, launcher, close };
}

export function appendMessage(log: HTMLDivElement, role: "user" | "bot", text: string) {
  const bubble = el("div", `csai-msg csai-msg-${role}`, text);
  log.appendChild(bubble);
  scrollToEnd(log);
  return bubble;
}

export function appendNote(log: HTMLDivElement, text: string) {
  log.appendChild(el("div", "csai-note", text));
  scrollToEnd(log);
}

export function appendToolTrace(log: HTMLDivElement, tools: string[]) {
  if (!tools.length) return;
  log.appendChild(el("div", "csai-tools", `⚙ ${tools.join(", ")}`));
  scrollToEnd(log);
}

export function appendQr(
  log: HTMLDivElement,
  qr: PaymentQr,
  amountText: string,
  allowedHosts: string[],
) {
  if (!isTrustedQrUrl(qr.qr_image_url, allowedHosts)) {
    // Refuse rather than render: an unexpected host is either a bug or an
    // attempt to put an attacker's QR in front of a paying customer.
    appendNote(log, "Mã QR chưa hiển thị được, mình nhắn shop gửi lại giúp em nha.");
    return;
  }

  const box = el("div", "csai-qr");
  box.appendChild(el("div", "csai-qr-code", `Đơn ${qr.order_code} — ${amountText}`));

  const image = el("img");
  image.src = qr.qr_image_url;
  image.alt = `Mã QR thanh toán đơn ${qr.order_code}`;
  image.loading = "lazy";
  box.appendChild(image);

  box.appendChild(el("div", "csai-qr-hint", `Nội dung chuyển khoản: ${qr.transfer_content}`));
  log.appendChild(box);
  scrollToEnd(log);
}

export function scrollToEnd(log: HTMLDivElement) {
  log.scrollTop = log.scrollHeight;
}

export function formatVnd(amount: number): string {
  // Formatting only. The amount itself is computed server-side; the widget knows
  // no prices, no exchange rate and no thresholds.
  return `${amount.toLocaleString("vi-VN")}đ`;
}
