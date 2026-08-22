# Kiến trúc hệ thống

Mô tả các thành phần chính, luồng dữ liệu, và mô hình xử lý của nền tảng AI bán hàng.

## Tổng quan

Hệ thống gồm ba phần chính:
1. **Inbound layer** (webhook, channel adapter): nhận tin từ Messenger/Instagram/Web, xác thực, parse.
2. **Agent layer** (orchestrator): guard → RAG → LLM → tool.
3. **Outbound layer** (notifier, Send API): gửi tin, bàn giao CSKH, thông báo.

```
     Messenger/Instagram                 Web Widget
            |                                 |
            v                                 v
    POST /api/webhooks/meta        /api/widget/chat
            |                                 |
            +---- HMAC verify + parse -------+
            |
            v
   Inbound service (transaction)
            |
            +-- dedup inbound_event
            +-- link/create conversation
            +-- insert message
            +-- commit
            |
            v
      enqueue worker
            |
            v
   Orchestrator (pipeline chung C3)
            |
            +-- guard (handoff/template/budget)
            +-- RAG (product + KB search)
            +-- LLM (chat model)
            +-- tools (reserve stock, create order, payment, handoff)
            |
            v
   Outbound decision
            |
            +-- check messaging_window (cửa sổ 24h)
            +-- send_api (Messenger/Instagram/Web)
            +-- handoff (pass_thread_control / notify)
```

---

## 1. Channel Adapter Layer

**Vị trí:** `src/channels/`

**Mục đích:** Trừu tượng hóa sự khác biệt giữa các kênh (Messenger, Instagram, Web, Telegram thông báo) thành một giao diện chung.

### 1.1 Base Contract

**File:** `src/channels/base_adapter.py`

```python
# NormalizedMessage — định dạng chung cho mọi kênh
class NormalizedMessage:
    sender_id: str                  # ID của người gửi (User ID Meta / Web)
    recipient_id: str               # ID của người nhận tin (Page ID / Web bot)
    text: str                       # Nội dung text
    message_id: str                 # Unique ID từ kênh
    timestamp: datetime             # Lúc phát sinh sự kiện
    message_type: str               # "text" / "sticker" / "voice" / ...
    metadata: dict                  # Raw payload từ API kênh

class BaseAdapter(ABC):
    async def send(self, recipient_id, message_type, content) -> str
    async def handle_webhook(self, payload) -> NormalizedMessage
    async def verify_credentials(self) -> bool
```

### 1.2 Adapter Registry

**File:** `src/channels/adapter_registry.py`

Mapping `channel.type` → adapter class. Ví dụ:

```python
ADAPTER_REGISTRY = {
    "messenger": MessengerAdapter,
    "instagram": InstagramAdapter,
    "telegram": TelegramAdapter,  # Chỉ dùng cho notify, không inbound
}

adapter = ADAPTER_REGISTRY[channel.type](channel, config)
```

---

## 2. Meta Adapter (Messenger + Instagram)

**Vị trí:** `src/channels/meta/`

### 2.1 Các module

| Module | Mục đích |
|--------|---------|
| `signature.py` | Verify HMAC-SHA256 trên raw body |
| `parser.py` | Parse webhook payload, lọc echo/delivery/read |
| `messaging_window.py` | Kiểm cửa sổ 24h, tag metadata |
| `send_api.py` | Gọi `POST /me/messages` để gửi tin |
| `adapter_base.py` | Logic chung Messenger + Instagram |
| `messenger_adapter.py` | Cụ thể Messenger (handoff qua `pass_thread_control`) |
| `instagram_adapter.py` | Cụ thể Instagram (Conversation Routing hoặc notify_only) |
| `inbound_service.py` | Xử lý transaction: dedup + conversation + message |
| `webhook_router.py` | FastAPI route `/api/webhooks/meta` |

### 2.2 HMAC Verify

**File:** `signature.py`

```python
def verify_signature(raw_body: bytes, signature_header: str, app_secret: str) -> bool:
    expected = hmac.new(
        app_secret.encode(),
        raw_body,
        hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, signature_header)
```

- Verify trên **body thô** (stream tự đầu, trước parse JSON)
- So sánh hằng thời gian (tránh timing attack)
- Sai chữ ký → 403, **không log** (chặn log injection)

### 2.3 Parser

**File:** `parser.py`

```python
def parse_webhook_payload(payload: dict) -> list[NormalizedMessage]:
    messages = []
    for entry in payload.get("entry", []):
        for messaging in entry.get("messaging", []):
            # Lọc
            if is_echo(messaging):
                continue  # Bot gửi, bỏ qua
            if is_delivery_receipt(messaging):
                continue  # Xác nhận giao, bỏ qua
            if is_read_receipt(messaging):
                continue  # Xác nhận đọc, bỏ qua
            
            msg = NormalizedMessage(
                sender_id=messaging["sender"]["id"],
                recipient_id=messaging["recipient"]["id"],
                text=messaging["message"].get("text", ""),
                message_id=messaging["message"]["mid"],
                timestamp=datetime.fromtimestamp(messaging["timestamp"] / 1000),
                ...
            )
            messages.append(msg)
    return messages
```

### 2.4 Messaging Window

**File:** `messaging_window.py`

```python
class MessagingWindow:
    def can_send(self, conversation, message_type="text", tag=None) -> bool:
        """
        Kiểm cửa sổ 24h.
        - Trong cửa sổ: gửi được
        - Ngoài cửa sổ + tag trong allowed_message_tags: gửi được
        - Ngoài cửa sổ + tag rỗng: không gửi (bot mặc định)
        """
        time_since_last = now() - conversation.updated_at
        IN_WINDOW = time_since_last <= timedelta(hours=24)
        
        if IN_WINDOW:
            return True
        
        if tag and tag in config.channels.allowed_message_tags:
            return True  # HUMAN_AGENT 7 ngày nếu config cho phép
        
        return False  # Ngoài cửa sổ, không tag → không gửi
```

**Ghi chú:** `channels.allowed_message_tags` mặc định **rỗng** (ngoài cửa sổ 24h không gửi).

### 2.5 Send API

**File:** `send_api.py`

```python
async def send_message(
    recipient_id: str,
    text: str,
    tag: str = None,
    access_token: str = None
) -> dict:
    """Gọi POST /me/messages (Facebook Sender API)"""
    payload = {
        "recipient": {"id": recipient_id},
        "message": {"text": text},
    }
    if tag:
        payload["tag"] = tag
    
    response = await httpx.post(
        f"{config.channels.meta_graph_base}/v{config.channels.meta_api_version}/me/messages",
        json=payload,
        params={"access_token": access_token},
        timeout=10,
    )
    
    if response.status_code >= 400:
        raise SendAPIError(response.text)
    
    return response.json()
```

### 2.6 Adapter Chính (Messenger + Instagram)

**File:** `adapter_base.py`, `messenger_adapter.py`, `instagram_adapter.py`

```python
class MessengerAdapter(BaseAdapter):
    async def send(self, recipient_id, message_type, content):
        # 1. Kiểm cửa sổ 24h
        if not messaging_window.can_send(conversation):
            logger.warning(f"Outside 24h window for {recipient_id}")
            return None
        
        # 2. Gửi
        result = await send_api(recipient_id, content)
        
        # 3. Nếu handoff: chuyển quyền
        if handoff_needed:
            await pass_thread_control(
                page_id=config.channels.meta_page_id,
                recipient_id=recipient_id,
                target_app_id=config.handoff.messenger_takeover_app_id,
                access_token=channel.token
            )

class InstagramAdapter(BaseAdapter):
    async def send(self, recipient_id, message_type, content):
        if not messaging_window.can_send(conversation):
            return None
        
        result = await send_api(recipient_id, content)
        
        if handoff_needed:
            if config.handoff.instagram_mechanism == "conversation_routing":
                try:
                    # Bậc A: gọi API
                    await pass_thread_control(
                        graph_base=config.channels.instagram_graph_base,
                        recipient_id=recipient_id,
                        ...
                    )
                except Exception as e:
                    # Rớt về bậc B
                    logger.warning(f"Conversation Routing failed: {e}, falling back to notify_only")
                    await notify_handoff(recipient_id)
            else:
                # Bậc B mặc định: notify
                await notify_handoff(recipient_id)
```

---

## 3. Inbound Service

**File:** `src/channels/meta/inbound_service.py`

### Luồng xử lý — MỘT transaction

```
1. Verify HMAC signature
   ↓
2. Parse webhook payload
   ↓
3. MỘT transaction bắt đầu:
   ├─ Dedup: coi message_id, drop nếu đã xử lý
   ├─ Link/create conversation
   ├─ Insert message
   ├─ Update conversation.updated_at
   └─ Commit
   ↓
4. Sau commit mới:
   ├─ Enqueue worker task
   └─ Return 200 (ngay)
```

### Dedup

```python
class InboundEvent(Base):
    id: int
    channel_id: int
    message_id: str              # Unique ID từ kênh
    payload: dict                # Raw JSON
    
    __table_args__ = (
        UniqueConstraint("channel_id", "message_id", name="uq_inbound_dedup"),
    )
```

Lần thứ 2 gặp cùng `message_id`:
- Constraint violation
- Session rollback
- Return 200 (không xử lý lại)

### Conversion Linking

Cứ khi có tin mới:

```python
# Tìm hội thoại theo (channel_id, external_thread_id)
# nếu không tìm thấy OR status='closed' → mở lại (không tạo mới)
conversation = db.query(Conversation).filter_by(
    channel_id=channel.id,
    external_thread_id=thread_id,
).first()

if not conversation or conversation.status == "closed":
    # Mở lại hoặc tạo mới
    conversation.status = "open"
    conversation.updated_at = now()
    db.add(conversation)
```

**Lý do:** Khách chỉ thấy MỘT thread ở Messenger; tạo hai dòng làm admin nói khác khách nhìn.

---

## 4. Webhook Router

**File:** `src/channels/meta/webhook_router.py`

```python
@router.post("/api/webhooks/meta")
async def handle_meta_webhook(request: Request, db: Session):
    raw_body = await request.body()
    signature = request.headers.get("X-Hub-Signature-256")
    
    # 1. Verify
    if not verify_signature(raw_body, signature, channel.secret):
        raise HTTPException(status_code=403)
    
    # 2. Parse
    payload = json.loads(raw_body)
    
    try:
        # 3. Inbound service
        await inbound_service.process(payload, channel)
    except Exception as e:
        logger.exception(e)
        # Webhook vẫn trả 200 kể cả lỗi
    
    # 4. Luôn trả 200 (Meta unsubscribe nếu 5xx)
    return {"status": "ok"}
```

**Ghi chú quan trọng:** Webhook **luôn trả 200** kể cả nội bộ lỗi. Nếu trả 5xx, Meta sẽ hủy subscribe trong vòng 1 giờ.

---

## 5. Notifier Layer

**Vị trí:** `src/channels/notify/`

### 5.1 Notifier Contract

**File:** `notifier.py`

```python
class Notifier(ABC):
    async def send(self, target: str, message: str) -> bool:
        """
        Gửi thông báo.
        target: địa chỉ đích (chat_id cho Telegram, email cho Email, ...)
        message: nội dung
        return: True nếu gửi thành công
        """
        pass
```

### 5.2 Telegram Adapter

**File:** `telegram_adapter.py`

```python
class TelegramNotifier(Notifier):
    def __init__(self, bot_token: str, api_base: str = "https://api.telegram.org"):
        self.bot_token = bot_token
        self.api_base = api_base
    
    async def send(self, target: str, message: str) -> bool:
        """target = chat_id"""
        response = await httpx.post(
            f"{self.api_base}/bot{self.bot_token}/sendMessage",
            json={"chat_id": target, "text": message},
            timeout=10,
        )
        return response.status_code == 200
```

### 5.3 Notify Targets (Config)

```python
# config.handoff.notify_targets
notify_targets: list[dict] = [
    {"type": "telegram", "target": "123456789"},  # chat_id
    {"type": "email", "target": "admin@example.com"},  # Email (chưa triển khai)
]
```

---

## 6. Orchestrator (Pipeline Chung)

**Vị trị:** `src/agent/chat_stream.py`

Cùng một orchestrator phục vụ cả ba đầu vào:
- `/api/internal/chat` (admin preview)
- `/api/widget/chat` (web widget)
- Worker xử lý inbound từ Messenger/Instagram/...

```python
async def orchestrate(
    conversation: Conversation,
    user_message: str,
    config_version: ConfigVersion,
    redact: bool = False,  # Lọc chi phí nếu là widget
):
    # 1. Guard
    if conversation.status == "handoff_human":
        return "Bạn đang nói với người thật."
    
    # 2. RAG
    context = await rag.search(user_message)
    
    # 3. LLM stream
    async for event in llm.stream(
        prompt=build_prompt(user_message, context),
        tools=[6 công cụ]
    ):
        if event.type == "token":
            yield {"type": "token", "data": event.data}
        elif event.type == "tool_call":
            # Gọi công cụ
            result = await tools[event.tool_name](event.args)
            yield {"type": "tool", "data": result}
    
    # 4. Handoff?
    if tool_called == "handoff":
        conversation.status = "handoff_human"
        await notify_cskh(...)
    
    yield {"type": "done", "tokens_in": ..., "tokens_out": ..., "cost_vnd": ...}
```

---

## 7. Cron Jobs

### H8 — Retry Handoff Notify

**File:** `src/worker/tasks/retry_handoff_notify.py`

```python
async def retry_handoff_notify():
    """
    Retry bàn giao không gửi được thông báo.
    - Lấy handoff_event với notified_at = NULL
    - Thử gửi lại
    - Nếu ok: cập nhật notified_at
    - Nếu quá 24h: ghi ERROR và bỏ cuộc
    """
    handoffs = db.query(HandoffEvent).filter(
        HandoffEvent.notified_at.is_(None),
        HandoffEvent.created_at > now() - timedelta(hours=24),
    )
    
    for handoff in handoffs:
        try:
            await notify_cskh(handoff)
            handoff.notified_at = now()
        except Exception as e:
            logger.warning(f"Notify still failing: {e}")
            if handoff.created_at < now() - timedelta(hours=24):
                logger.error(f"Handoff {handoff.id} abandoned (24h+)")
    
    db.commit()
```

### H10 — Retry Unanswered

**File:** `src/worker/tasks/retry_unanswered.py`

```python
async def retry_unanswered():
    """
    Quét inbound_event chưa link message (giao dịch bất hoàn).
    - Tìm inbound_event với message_id = NULL
    - Đó là dấu hiệu giao dịch ingest chết giữa chừng
    - Ghi ERROR cho người xử lý (không tự sửa)
    """
    orphans = db.query(InboundEvent).filter(
        InboundEvent.message_id.is_(None),
    )
    
    for orphan in orphans:
        logger.error(f"Orphaned inbound_event {orphan.id}: ingestion died mid-transaction")
```

---

## 8. Migration 0005

**File:** `alembic/versions/0005_*.py`

Thêm cột:

```sql
ALTER TABLE channel
ADD COLUMN webhook_subscribed_at TIMESTAMPTZ,
ADD COLUMN token_expires_at TIMESTAMPTZ,
ADD COLUMN last_error VARCHAR,
ADD COLUMN last_error_at TIMESTAMPTZ;

ALTER TABLE inbound_event
ADD COLUMN message_id VARCHAR;

-- Partial index cho orphan sweep
CREATE INDEX idx_inbound_event_orphan ON inbound_event(id)
WHERE message_id IS NULL;
```

---

## 9. Config Sections

### `channels` Section

**File:** `src/config/channel_sections.py`

```python
class ChannelsSection(SectionModel):
    meta_api_version: str = "v25.0"  # Facebook Graph API version
    allowed_message_tags: list[str] = []  # ["HUMAN_AGENT"] để enable
    meta_graph_base: str = "https://graph.facebook.com"
    instagram_graph_base: str = "https://graph.instagram.com"
    unsupported_message_reply: str = "Xin lỗi, tin nhắn này chưa được hỗ trợ."
```

### Extended `handoff` Section

```python
class HandoffSection(SectionModel):
    messenger_takeover_app_id: str = "263902037430900"  # Page Inbox (chưa xác nhận)
    instagram_mechanism: Literal["notify_only", "conversation_routing"] = "notify_only"
    web_widget_ask_phone: bool = True
    notify_targets: list[dict] = [
        {"type": "telegram", "target": "..."}
    ]
```

---

## 10. Admin Endpoints

| Endpoint | Phương thức | Mục đích |
|----------|-------------|---------|
| `/api/admin/channels/{id}/test-connection` | POST | Bắn webhook test để verify credentials |
| `/api/admin/channels/{id}/subscribe` | POST | Đăng ký webhook (cập nhật webhook_subscribed_at) |
| `/api/admin/channels/{id}/secondary-receivers` | GET | Lấy app id của Page Inbox từ Facebook (giá trị thật) |
| `/api/admin/conversations/{id}/resume` | POST | Mở lại hội thoại đã đóng |

---

## 11. Database Schema (Quan trọng)

```
channel
├─ id (PK)
├─ workspace_id (FK)
├─ type ("messenger" / "instagram" / "web" / "telegram")
├─ name
├─ credentials_encrypted (Page token hoặc Bot token)
├─ webhook_subscribed_at
├─ token_expires_at
├─ last_error
├─ last_error_at
└─ ...

inbound_event
├─ id (PK)
├─ channel_id (FK)
├─ message_id (FK → message, nullable)  ← Orphan indicator
├─ payload (raw JSON)
├─ created_at
└─ (UNIQUE: channel_id + message_id from API)

conversation
├─ id (PK)
├─ channel_id (FK)
├─ external_thread_id (từ Messenger/Instagram)
├─ status ("open" / "handoff_human" / "closed")
├─ updated_at
└─ (UNIQUE: channel_id + external_thread_id)

message
├─ id (PK)
├─ conversation_id (FK)
├─ sender_id
├─ text
├─ created_at
└─ ...

handoff_event
├─ id (PK)
├─ conversation_id (FK)
├─ handoff_type ("human" / "cskh")
├─ notified_at (NULL → chưa gửi notification)
├─ notify_result (error message nếu lỗi)
└─ created_at
```

---

## 12. Security

| Khía cạnh | Cơ chế |
|-----------|--------|
| Webhook verify | HMAC-SHA256 on raw body, constant-time compare |
| Bad signature | 403, no logging (chặn log injection) |
| Credentials | MultiFernet encrypted, rotatable key ring |
| Sender ID | Không dùng suy quyền — kênh xác định bằng `recipient_id` |
| Nội dung tin | Không log full (chặn PII) |
| Admin endpoints | Require role `admin` |
| Notification content | Không chứa nội dung tin khách (CSKH mở admin để đọc) |

---

## 13. Production Deployment (Phase 07)

Chi tiết vận hành hằng ngày (deploy, backup, xoay credential, xử lý sự cố) nằm ở
[`docs/operations-runbook.md`](operations-runbook.md). Phần dưới chỉ mô tả *hình dạng*
của hệ thống khi chạy thật.

### Topology

```
Internet (HTTPS 443)
    ↓
Caddy (reverse proxy + HTTPS auto, header bảo mật)
    ├─ /              → admin build (React SPA)
    ├─ /widget.js     → widget build
    └─ /api/*         → api container (uvicorn)

Internal network (Docker bridge):
    api (8000)        ← DATABASE_URL → db (5432, pgdata volume)
      ↓
    Redis (6379, cache + rate limit + Taskiq queue)
      ↓
    worker (Taskiq consumer, 1 instance mặc định)
      ├─ cron: sync catalog, backup, purge PII, monitor alerts
      ├─ webhook retry (handoff, unanswered)
      └─ → Haravan API (orders, catalog)
      
    scheduler (systemd-like taskiq runner, 1 instance)
      └─ periodic jobs scheduled theo config
```

### File Config

- `docker-compose.yml` (base, dev defaults)
- `docker-compose.prod.yml` (overlay, prod overrides)
- `docker/Caddyfile` (reverse proxy, HTTPS, SSE routes)

### Key Production Settings

- **DB/Redis:** NO host port mapping (`ports: !reset []`)
- **All service:** restart policy `unless-stopped`, healthcheck
- **Resource limits:** CPU/memory per service từ env var
- **DATABASE_URL:** sinh từ POSTGRES_* env, không hardcode
- **Credential:** từ `.env` server, không baked vào image

---

### Giám sát và retention

- `GET /api/admin/metrics` (yêu cầu phiên admin) trả JSON: đếm request/lỗi/độ trễ trong
  tiến trình, độ sâu hàng đợi Redis, tuổi heartbeat của worker, khả năng kết nối DB/Redis.
  Xem `src/app/metrics.py`.
- Cron `monitor_alerts` đánh giá 6 quy tắc cảnh báo theo `config.alerts.*` và gửi qua
  `Notifier` của Phase 05. Xem `src/worker/tasks/alert_rules.py`.
- Cron `purge_expired_data` xoá/ẩn dữ liệu quá hạn theo `config.privacy.*`
  (mặc định `privacy.enabled=false`, chờ chủ hệ thống chốt). Xem
  `src/worker/tasks/purge_expired_data.py`.
- Ngưỡng, chu kỳ và cửa sổ retention đều là config — chi tiết thao tác ở runbook.

---

## 14. Training Module (Phase 06)

**Vị trí:** `src/training/`

### 14.1 Scenario Runner

**File:** `scenario_runner.py`, `scenario_turn.py`, `simulated_customer.py`

```python
async def run_scenario(scenario: Scenario, config_version: ConfigVersion):
    """
    Simulate customer (cheap model) + real bot (production orchestrator)
    Một conversation sandbox, mỗi turn:
    1. Simulated customer generates next message
    2. Orchestrator answers (real pipeline)
    3. Check assertions
    4. Track token + VND spent
    5. Abort if budget exceeded
    """
    for turn in scenario.turns:
        customer_msg = await simulated_customer.generate_next(
            conversation_history,
            scenario.goal
        )
        
        # Real bot
        async for event in orchestrate(
            conversation=conversation,
            user_message=customer_msg,
            config_version=config_version,
        ):
            if event.type == "token":
                spent_tokens += event.count
                spent_vnd += calculate_cost(event.count, config)
            
            # Abort if budget exceeded
            if spent_vnd > config.training.scenario_budget_tokens:
                return RunResult(status="aborted_budget")
        
        # Run assertions
        for assertion in scenario.assertions:
            if not assertion.check(conversation):
                return RunResult(status="failed", failed_assertion=assertion.name)
    
    return RunResult(status="passed")
```

### 14.2 Assertions (10 functions)

**File:** `assertions.py`

```python
# Registry
assertion_registry = {
    "tool_called": tool_called,           # (name: str) → bool
    "tool_not_called": tool_not_called,   # (name: str) → bool
    "order_created": order_created,       # () → bool
    "order_count_equals": order_count_equals,   # (count: int) → bool
    "order_total_equals": order_total_equals,   # (amount: float) → bool
    "reply_contains": reply_contains,     # (text: str) → bool
    "reply_not_contains": reply_not_contains,   # (text: str) → bool
    "max_sentences": max_sentences,       # (count: int) → bool
    "handoff_triggered": handoff_triggered,     # () → bool
    "no_price_outside_catalog": no_price_outside_catalog,  # () → bool
}
```

Mỗi function:
- Không gọi LLM
- Não gọi network (pure logic)
- CI-runnable

### 14.3 Few-shot Examples

**File:** `few_shot_service.py`

**Flow:**
```
1. Admin chỉnh sửa bot reply trong transcript
   → POST /api/admin/messages/{id}/correction
   → save to message.corrected_content

2. Admin mark "use as few-shot"
   → embed text
   → store in few_shot_example table

3. Runtime (orchestrator):
   - Embed user message
   - Search few_shot_example by similarity (top-k)
   - Inject vào prompt DYNAMIC block
   - Format: <<<DATA [few_shot_examples] DATA>>>
```

**Prompt structure:**
```
1. Hard rules (system rules, not negotiable)
2. Static context (catalog, KB, payment info)
3. <<< Few-shot examples (from few_shot_example, top-k by embedding) >>>
4. <<< Catalog products >>>
5. User message + history
```

### 14.4 Scenario Service

**File:** `scenario_service.py`

```python
class Scenario(Base):
    id: int
    workspace_id: int
    name: str
    description: str
    goal: str              # What the scenario tests
    
    # Dynamic scenario (system generates turns) or static (pre-defined)
    turns: list[ScenarioTurn]
    assertions: list[AssertionConfig]
    
    config_version_snapshot: dict  # Config state when created
    is_published: bool
    published_at: datetime
    
    created_at: datetime
    updated_at: datetime
```

**API endpoints:**
- `GET /api/admin/training/scenarios` — list
- `POST /api/admin/training/scenarios` — create
- `GET /api/admin/training/scenarios/{id}` — detail (compare draft vs. published)
- `PATCH /api/admin/training/scenarios/{id}` — update (draft only)
- `POST /api/admin/training/scenarios/{id}/publish` — publish (config check + acknowledge)
- `DELETE /api/admin/training/scenarios/{id}` — delete (draft only)

### 14.5 Scenario Run History

**File:** `models.py` (ScenarioRun table)

```python
class ScenarioRun(Base):
    id: int
    scenario_id: int
    config_version_id: int  # Which config version was tested
    
    status: str  # "running" / "passed" / "failed" / "aborted_budget"
    
    tokens_used: int
    cost_vnd: float
    
    failed_assertion_name: str  # Only if status="failed"
    
    started_at: datetime
    completed_at: datetime
```

**Batch runner:**
- `POST /api/admin/training/runs/batch` — run all scenarios
- `GET /api/admin/training/runs` — list history
- Cron task H8: sweep stale runs, clean old conversation

### 14.6 Correction Router

**File:** `correction_router.py`

```python
@router.post("/api/admin/messages/{message_id}/correction")
async def record_correction(
    message_id: int,
    corrected_content: str,
    mark_for_training: bool = False,
):
    """
    Save corrected bot reply.
    Optionally mark to embed + few-shot later.
    """
    message = db.query(Message).get(message_id)
    message.corrected_content = corrected_content
    
    if mark_for_training:
        # Emit event for async embedding
        await enqueue_embedding_task(message)
    
    db.commit()
    return {"status": "ok"}
```

### 14.7 Admin UI

**Page:** "Huấn luyện" (Training)

**Tabs:**
1. **Scenarios**: List tất cả scenario (draft + published). Edit draft. Publish (config check + acknowledge). Delete.
2. **Runs**: History của scenario runs. Filter by status/scenario. See tokens + cost + failed assertions.
3. **Few-shot examples**: Danh sách corrected replies đã embed. Delete để unuse.

**Config check before publish:**
```python
def check_scenario_vs_config(scenario, config):
    """
    Đảm bảo scenario test đúng config hiện tại
    (không test cái config cũ mà đã quên update)
    """
    if scenario.config_version_snapshot.llm.model != config.llm.model:
        raise ConfigMismatchError("LLM model đã thay đổi")
    
    if scenario.config_version_snapshot.budget != config.budget:
        raise ConfigMismatchError("Budget thay đổi")
    
    # Require admin tick "acknowledge these differences"
```

---

## 15. Known Limitations

1. **E2E dev mode (Bước 18)** chưa chạy — cần Meta app thật + HTTPS công khai.
2. **Instagram Conversation Routing scope** chưa xác nhận từ tài liệu chính chủ.
3. **Nhắc đơn ngoài cửa sổ 24h** ghi nợ — cần Utility Template / Marketing Messages API (chi phí riêng).
4. **Zalo OA / TikTok** có chỗ cắm adapter, chưa triển khai.
5. **Webhook Haravan push sản phẩm** — cơ sở hạ tầng sẵn, chưa implement logic.
6. **Few-shot embeddings performance** — chưa đo ở quy mô 1000+ examples.
