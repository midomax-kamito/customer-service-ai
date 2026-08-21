/**
 * The widget's behaviour: open a session, send a turn, render what comes back.
 *
 * Split out of `index.ts` so that file stays a bootstrapper — read the script
 * tag, inject styles, build the DOM, hand over. All the interesting decisions
 * (what to do on a 401, on a 429, on a handoff) live here.
 */

import { ApiError, WidgetApi, type DoneData, type ErrorData, type SessionInfo } from "./api";
import { clearToken, readToken, writeToken } from "./storage";
import {
  appendMessage,
  appendNote,
  appendQr,
  appendToolTrace,
  formatVnd,
  scrollToEnd,
  type WidgetHandles,
} from "./ui";

const HANDOFF_NOTE = "Shop đã chuyển cuộc trò chuyện cho nhân viên hỗ trợ.";
const RATE_LIMIT_NOTE = "Mình nhắn hơi nhanh, chờ một chút rồi gửi tiếp giúp em nha.";
const OFFLINE_NOTE = "Khung chat đang tạm ngưng, mình quay lại sau giúp em nha.";

export class Widget {
  private session: SessionInfo | null = null;
  private busy = false;
  private controller: AbortController | null = null;

  constructor(
    private readonly api: WidgetApi,
    private readonly ui: WidgetHandles,
  ) {
    ui.launcher.addEventListener("click", () => void this.open());
    ui.close.addEventListener("click", () => this.setOpen(false));
    ui.form.addEventListener("submit", (event) => {
      event.preventDefault();
      void this.send();
    });
    ui.contactSend.addEventListener("click", () => void this.sendContact());
  }

  private setOpen(open: boolean) {
    this.ui.root.setAttribute("data-open", open ? "true" : "false");
    if (open) this.ui.input.focus();
    else this.ui.launcher.focus();
  }

  private async open() {
    this.setOpen(true);
    if (this.session) return;

    try {
      const info = await this.api.openSession(readToken());
      writeToken(info.session_token);
      this.session = info;
      this.ui.input.maxLength = info.max_message_chars;

      for (const turn of info.history) {
        appendMessage(this.ui.log, turn.role === "user" ? "user" : "bot", turn.content);
      }
      if (info.handoff) this.showHandoff();
    } catch (error) {
      // A rejected token is already handled server-side (it starts a new chat),
      // so anything reaching here is the channel being off or the API being down.
      clearToken();
      appendNote(this.ui.log, error instanceof ApiError ? error.message : OFFLINE_NOTE);
    }
  }

  private showHandoff() {
    appendNote(this.ui.log, HANDOFF_NOTE);
    if (this.session?.ask_phone) this.ui.contact.style.display = "block";
  }

  private setBusy(busy: boolean) {
    this.busy = busy;
    this.ui.send.disabled = busy;
    this.ui.input.disabled = busy;
  }

  private async send() {
    const text = this.ui.input.value.trim();
    if (!text || this.busy || !this.session) return;

    appendMessage(this.ui.log, "user", text);
    this.ui.input.value = "";
    this.setBusy(true);

    const bubble = appendMessage(this.ui.log, "bot", "");
    const tools: string[] = [];
    this.controller = new AbortController();

    try {
      await this.api.chat(
        this.session.session_token,
        text,
        {
          onToken: (delta) => {
            // `+=` on textContent, never innerHTML: the model's output is text.
            bubble.textContent += delta;
            scrollToEnd(this.ui.log);
          },
          onTool: (tool) => tools.push(tool),
          onDone: (data) => this.finishTurn(bubble, tools, data),
          onError: (data) => this.finishTurn(bubble, tools, data, data.message),
        },
        this.controller.signal,
      );
    } catch (error) {
      if (!(error instanceof ApiError)) {
        appendNote(this.ui.log, OFFLINE_NOTE);
      } else if (error.status === 429) {
        appendNote(this.ui.log, RATE_LIMIT_NOTE);
      } else if (error.status === 401) {
        // The session expired mid-chat. Drop it and let the next open ask for a
        // new one; the server still holds the transcript.
        clearToken();
        this.session = null;
        appendNote(this.ui.log, "Phiên chat đã hết hạn, mình mở lại giúp em nha.");
      } else {
        appendNote(this.ui.log, error.message);
      }
      if (!bubble.textContent) bubble.remove();
    } finally {
      this.controller = null;
      this.setBusy(false);
      this.ui.input.focus();
    }
  }

  /**
   * Close out a turn, whether it ended in `done` or in `error`.
   *
   * Both endings need the same three things: drop the reply bubble if nothing
   * was ever streamed into it, show which tools ran, and surface a handoff.
   * Handling them in two places is how the provider-failure path ended up
   * leaving an empty grey bubble and no call-back form.
   */
  private finishTurn(
    bubble: HTMLElement,
    tools: string[],
    data: DoneData & ErrorData,
    fallbackText?: string,
  ) {
    if (!bubble.textContent && fallbackText) bubble.textContent = fallbackText;
    if (!bubble.textContent) bubble.remove();
    appendToolTrace(this.ui.log, tools);

    if (data.payment_qr) {
      appendQr(
        this.ui.log,
        data.payment_qr,
        formatVnd(data.payment_qr.amount),
        this.session?.qr_image_hosts ?? [],
      );
    }
    if (data.handoff) this.showHandoff();
  }

  private async sendContact() {
    const phone = this.ui.contactInput.value.trim();
    if (!phone || !this.session) return;

    this.ui.contactSend.disabled = true;
    try {
      const result = await this.api.submitContact(this.session.session_token, phone);
      appendNote(this.ui.log, result.message);
      if (result.ok) this.ui.contact.style.display = "none";
    } catch (error) {
      appendNote(this.ui.log, error instanceof ApiError ? error.message : OFFLINE_NOTE);
    } finally {
      this.ui.contactSend.disabled = false;
    }
  }
}

