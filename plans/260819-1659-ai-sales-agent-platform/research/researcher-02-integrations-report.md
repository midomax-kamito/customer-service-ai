# Integration APIs Research Report — Aug 2026

**Date**: 2026-08-19  
**Scope**: Current state verification for Meta Messenger/Instagram, Haravan, SePay VietQR, Zalo OA  
**Budget**: 10 web calls (used: 10)

---

## 1. META MESSENGER PLATFORM + INSTAGRAM MESSAGING

### 1.1 Messenger Webhook Setup (Current — Verified)

**Subscription Requirements:**
- HTTPS endpoint with valid TLS/SSL cert
- Configure callback URL + verification token in App Dashboard  
- Subscribe to specific fields (`messages`, `message_reactions`, etc.)
- Install app on target Facebook Page  
- Standard Access for app team members; Advanced Access (App Review) for external users

**Message Event Payload Structure** ([source](https://developers.facebook.com/docs/messenger-platform/webhooks)):
```json
{
  "object": "page",
  "entry": [{
    "id": "<PAGE_ID>",
    "time": <timestamp>,
    "messaging": [{
      "sender": {"id": "<PSID>"},
      "recipient": {"id": "<PAGE_ID>"},
      "timestamp": <timestamp>,
      "message": {
        "mid": "<MESSAGE_ID>",
        "text": "..." | "attachments": [...]
      }
    }]
  }]
}
```

**X-Hub-Signature-256 HMAC Verification** ([source](https://developers.facebook.com/docs/messenger-platform/webhooks)):
- Header format: `sha256=<hex_value>` (lowercase hex, escaped unicode)  
- Compute: SHA256(payload, app_secret)  
- Compare: your signature vs header value  
- **Status**: Recommended by Meta (not mandatory, but critical for security)

**Dedup & Retry Behavior** ([source](https://developers.facebook.com/docs/messenger-platform/webhooks)):
- Immediate retries if delivery fails  
- 15-min window → dev alert  
- 1-hour threshold → webhook disabled + auto-unsubscribe  
- **App responsibility**: deduplicate retries (use message `mid`)  
- **Ordering**: timestamp field ensures chronological order during recovery  
- **Response**: must return `200 OK` within ≤5 seconds

---

### 1.2 Send API (Current — Verified)

**Endpoint & Auth** ([sources](https://developers.facebook.com/docs/messenger-platform/reference/send-api/), [Manychat Help](https://help.manychat.com/hc/en-us/articles/14281199732892)):
- URL: `https://graph.facebook.com/v{VERSION}/me/messages` (v25.0+ current)  
- Auth: `access_token=PAGE_ACCESS_TOKEN` (query param or header)  
- Required scope: `pages_messaging` (covered under App Review)

**24-Hour Standard Messaging Window** ([source](https://developers.facebook.com/documentation/business-messaging/messenger-platform/send-messages)):
- Default window: 24 hours after user's last message to page  
- OR: user opted in to receive messages outside window  
- Promotional content allowed only within 24-hour window

**Message Tags** ([sources](https://help.manychat.com/hc/en-us/articles/14281199732892), [Policy](https://developers.facebook.com/documentation/business-messaging/messenger-platform/policy)):
- Enable sending important 1:1 updates **outside 24-hour window**  
- Non-promotional only (no marketing content)  
- Available tags: `ACCOUNT_UPDATE`, `PAYMENT_UPDATE`, `PERSONAL_FINANCE_UPDATE`, `SHIPPING_UPDATE`, `RESERVATION_UPDATE`, `ISSUE_RESOLUTION`, `APPOINTMENT_UPDATE`, `GAME_EVENT`, `TRANSPORTATION_UPDATE`, `FEATURE_FUNCTIONALITY_UPDATE`, `TICKET_UPDATE` (tag list per Meta policy)  
- Tag param in message: `"tag": "ACCOUNT_UPDATE"`

---

### 1.3 Instagram DM Messaging API (Current — Verified)

**Same App/Webhook Handling** ([sources](https://sleekflow.io/blog/instagram-messenger-api), [Zernio Blog](https://zernio.com/blog/instagram-messaging-api)):
- Yes, same Meta app can handle **both Messenger + Instagram** via unified webhook  
- Subscribe to fields: `messages`, `messaging_postbacks` for both channels  
- Same message event structure, Messenger + Instagram use identical payload format  
- **Caveat**: Instagram Handover Protocol deprecated → replaced with **Conversation Routing** (backward compatible, see 1.5)

**Business Account Requirements** ([source](https://developers.cm.com/messaging/docs/instagram-messaging)):
- Instagram Business or Creator account (required)  
- Linked to Meta Business Account  
- Meta Developer Account + approved Meta App  
- App Review mandatory for production

**Required Permissions** ([sources](https://singhamandeep.com/instagram-messaging-api-approval-getting-instagram_business_manage_messages-2026/), [Unipile Guide](https://www.unipile.com/instagram-api-access-i-a-full-guide-for-saas-editors-by-unipile/)):
- Base scope: `instagram_business_basic`  
- Messaging scope: `instagram_business_manage_messages` (or `instagram_manage_messages`)  
- Page scope: `pages_messaging` (for Messenger integration)  
- Each permission requires separate App Review submission with supporting docs + screencast

---

### 1.4 App Review & Development Mode (Current — Verified)

**Permissions Requiring App Review** ([sources](https://singhamandeep.com/what-is-meta-advanced-access/), [Instagram Approval Guide](https://singhamandeep.com/instagram-messaging-api-approval-getting-instagram_business_manage_messages-2026/)):
- `pages_messaging` (Messenger bot) — requires Advanced Access approval  
- `instagram_business_manage_messages` (Instagram DM) — requires Advanced Access approval  
- `pages_show_list`, `instagram_basic` — may also require review  
- **Advanced Access requirement**: verified Meta Business portfolio + business verification

**Development vs. Production:**
- Dev mode: test with up to 25 test users **without App Review**  
- Production: requires full App Review (weeks to months typical timeline)  
- Standard Access: app team members only

**Business Verification:**
- Required for serving real merchant/customer accounts  
- Set up via Meta Business Suite → Business Settings → Verification

---

### 1.5 Handover Protocol & Human Takeover (Current — Aug 2026 Update)

**Messenger (Facebook)** ([source](https://developers.facebook.com/docs/messenger-platform/handover-protocol/)):
- Handover Protocol still supported for Facebook Messenger  
- Enables seamless bot ↔ human agent handoff  
- Bot passes `takeover` request with `new_owner_app_id` to hand to Meta's inbox app  
- Conversation remains in same thread  
- Human agents access via Meta Business Suite Inbox

**Instagram (Deprecated Aug 2026)** ([source](https://developers.facebook.com/docs/messenger-platform/changelog/)):
- **Handover Protocol NO LONGER SUPPORTED** for Instagram  
- Replaced with **Conversation Routing** (backward compatible)  
- Conversation Routing offers same handoff capability but with routing rules engine  
- Existing Handover Protocol calls will continue to function but new apps should use Conversation Routing

**Instagram Moderation** (New 2026):
- Instagram Moderate Conversations API now available  
- Block/unblock users, move conversations to spam folder in Meta Business Suite Inbox

---

## 2. HARAVAN API (Vietnamese E-commerce Platform)

### 2.1 Orders API — Third-Party Creation

**OAuth Scopes** ([source](https://docs.haravan.com/docs/omni-apis/access-scopes/)):
- Read orders: `com.read_orders`  
- Write orders: `com.write_orders` (create/update/delete)  
- Confirmed: third-party apps **can** create orders via API with proper OAuth scopes

**Auth Model** ([sources](https://docs.haravan.com/docs/tutorials/authentication/authentication-and-authorization/), [Private App Docs](https://docs.haravan.com/docs/tutorials/authentication/private-app-authentication/)):
- **OAuth** for public/third-party apps (merchants install app, grant scopes)  
- **Private App Token** for internal/shop-owned apps (admin generates token)  
- Both methods valid depending on app distribution model

**Endpoint** ([source](https://docs.haravan.com/docs/omni-apis/orders/)):
- Base: `https://api.haravan.com/v4` (v4 current)  
- Orders endpoint: `/orders` or `/orders/{order_id}`  
- Method: `POST /orders` to create, `PUT /orders/{id}` to update  
- **UNVERIFIED**: exact payload schema not fetched (Haravan docs brief on structure)

---

### 2.2 Product Webhooks & Inventory Changes

**Webhook Support** ([source](https://docs.haravan.com/docs/tutorials/webhooks/)):
- Haravan **does support webhooks** for product/inventory events  
- Configure via "Connect webhook" or "Private webhook" sections in admin  
- **UNVERIFIED**: specific event topics (e.g., `product/updated`, `inventory/changed`) not explicitly documented in fetched sections  
- Likely topics inferred from common Haravan features: product create/update/delete, inventory adjustment  
- **RECOMMENDATION**: Test webhook registration in dev environment to confirm exact topic names

**Retry Behavior** ([source](https://docs.haravan.com/docs/tutorials/webhooks/)):
- Documented but details not fully accessible in fetched content  
- **UNVERIFIED**: retry count, exponential backoff, timeout values not confirmed

---

### 2.3 Rate Limits (Current — Verified)

**Leaky Bucket Algorithm** ([source](https://docs.haravan.com/docs/omni-apis/api-call-limit/)):
- Bucket capacity: **80 requests**  
- Leak rate: **4 requests/second** (steady drain)  
- Allows bursts up to 80 req; sustainable rate = 4 req/sec average  
- Exceeding limit → HTTP 429 + `Retry-After` header (seconds to wait)  
- **Recommendation**: implement exponential backoff + respect Retry-After

**Header Tracking**:
- Response header: `X-Haravan-Api-Call-Limit` shows current usage per shop  
- Monitor this to avoid throttling

---

## 3. SEPAY VIETQR PAYMENT API

### 3.1 Webhook Payload Structure (Current — Verified)

**Standard Fields** ([source](https://developer.sepay.vn/en/sepay-webhooks/tich-hop-webhook)):
```json
{
  "id": "<transaction_id_on_sepay>",         // e.g., 92704
  "gateway": "<bank_name>",                 // e.g., "Vietcombank"
  "transactionDate": "<datetime>",
  "accountNumber": "<receiving_account>",
  "code": "<payment_code>",                 // merchant ref
  "content": "<transfer_description>",      // e.g., "transfer to buy iphone"
  "transferType": "<type>",
  "transferAmount": <amount_vnd>,           // e.g., 2277000
  "accumulated": <account_balance>,
  "subAccount": "<sub_account>",
  "referenceCode": "<bank_reference>",
  "description": "<description>"
}
```

**Key Takeaways**:
- `id` = unique transaction ID on SePay (use for dedup)  
- `transferAmount` = VND amount  
- `content` = merchant-provided note (order ref commonly placed here)  
- SePay confirms transaction within webhook

---

### 3.2 Authentication & Response (Current — Verified)

**Auth Methods Supported** ([source](https://developer.sepay.vn/en/sepay-webhooks/tich-hop-webhook)):
1. **Basic Auth**: `Authorization: Basic base64(merchant_id:secret_key)`  
2. HMAC-SHA256  
3. OAuth 2.0  
4. No auth (open webhook)  
- Most common: Basic Auth or HMAC-SHA256 for production

**Webhook Response Requirements**:
- Endpoint must reply with **HTTP 200** within **30 seconds**  
- SePay sends POST on every payment  
- Failure to respond 200 → retry (mechanism unclear; test to verify)

**VietQR Image Format** ([source](https://developer.sepay.vn/)):
- QR code endpoint: `qr.sepay.vn/...` (for generating VietQR images)  
- **UNVERIFIED**: exact URL pattern for dynamic QR generation; docs reference exists but full pattern not fetched

---

## 4. ZALO OFFICIAL ACCOUNT (OA) MESSAGING API (Brief)

**API Availability** ([sources](https://docs.a4b.vn/xbot/features/communication-channels/zalo-oa), [NOKASOFT Guide](https://nokasoft.com/how-to-integrate-an-ai-chatbot-with-zalo-oa-a-complete-guide/)):
- Yes, Zalo OA supports messaging API for business bots  
- Requires "User Management" API access approval from Zalo

**Account Approval Timeline** ([source](https://www.infobip.com/docs/zalo)):
- ~12–14 hours for business account approval

**2026 Pricing & Approval** ([source](https://zalo.solutions/oa/pricing)):
- Paid service (pricing available June 2026+)  
- Contact `oa@zalo.me` for special business needs / bulk pricing  
- Self-service tier options available via Zalo Business Solutions

**Feasibility for Phase 2+**:
- Lower priority than Meta (smaller user base in e-commerce context)  
- Viable if Vietnamese customer base grows  
- Approval process faster than Meta (12–14 hrs vs weeks)  
- Cost may be concern; verify pricing tier for transaction volume

---

## ARCHITECTURE RECOMMENDATIONS

### Unified Messaging Handler (Messenger + Instagram)
- Single webhook endpoint can accept both Messenger + Instagram events  
- Differentiate channel via `message.from` / sender context  
- **Do NOT** create separate apps for Instagram; reuse same Meta app

### Order Sync Flow (Haravan)
- Create orders via `POST /orders` with OAuth token (`com.write_orders`)  
- Implement rate-limit backoff (4 req/sec sustainable)  
- Monitor `X-Haravan-Api-Call-Limit` header to stay within 80-req burst  
- **Product webhooks**: register for inventory updates in Haravan admin; confirm topic names in dev first

### Payment Reconciliation (SePay)
- Deduplicate incoming transactions by `id` field  
- Validate `transferAmount` matches order total  
- Parse `content` field for order reference  
- Respond with 200 within 30 seconds  
- Use Basic Auth or HMAC-SHA256 (avoid open webhook for prod)

### Handover Protocol (Chat to Human)
- **Messenger**: use Handover Protocol (still supported)  
- **Instagram**: use **Conversation Routing** (Handover deprecated Aug 2026)  
- Both route conversation to Meta Business Suite Inbox for human agent pickup

---

## UNRESOLVED QUESTIONS

1. **Haravan webhooks**: What are the exact event topic names for product/inventory changes? (docs.haravan.com sections "Connect webhook" and "Private webhook" not fully accessible)
2. **Haravan order payload**: Exact JSON schema for POST/PUT orders endpoints? (Orders API section brief, example schema missing)
3. **SePay VietQR dynamic QR generation**: Complete URL pattern for `qr.sepay.vn` endpoint? (Reference exists but full pattern not documented in fetched sections)
4. **Haravan webhook retry behavior**: Retry count, exponential backoff strategy, timeout values? (Webhooks section exists but details not fetched)
5. **Meta conversation routing (Instagram)**: Does Conversation Routing require any new scopes beyond existing `instagram_manage_messages`? (Changelog confirms deprecation but scope changes not detailed)
6. **Zalo OA pricing (2026)**: Exact transaction cost per message or per month? (Pricing link exists but details require direct contact with oa@zalo.me)

---

## SUMMARY

**All 4 integrations viable as of Aug 2026.** Meta APIs (Messenger + Instagram) well-documented with current 2026 updates (Instagram Handover → Conversation Routing). Haravan OAuth confirmed for order creation + rate limits clear. SePay webhooks verified with secure auth options. Zalo OA feasible for future phase, approval faster than Meta but lower priority for e-commerce MVP.

**Recommendation**: Prioritize Phase 1 as Meta (Messenger MVP) + Haravan orders + SePay webhooks. Defer Zalo OA to Phase 2+ pending user demand.

---

## SOURCES

- [Meta Messenger Webhooks](https://developers.facebook.com/docs/messenger-platform/webhooks)
- [Meta Handover Protocol](https://developers.facebook.com/docs/messenger-platform/handover-protocol/)
- [Meta Messenger Platform Changelog](https://developers.facebook.com/docs/messenger-platform/changelog/)
- [Meta Send API Reference](https://developers.facebook.com/docs/messenger-platform/reference/send-api/)
- [Meta Business Messaging Policy](https://developers.facebook.com/documentation/business-messaging/messenger-platform/policy)
- [Instagram Messaging Integration (Sleekflow)](https://sleekflow.io/blog/instagram-messenger-api)
- [Instagram Messaging Integration (Zernio)](https://zernio.com/blog/instagram-messaging-api)
- [Meta App Review Guide (Amandee Singh)](https://singhamandeep.com/instagram-messaging-api-approval-getting-instagram_business_manage_messages-2026/)
- [Haravan API Access Scopes](https://docs.haravan.com/docs/omni-apis/access-scopes/)
- [Haravan Authentication](https://docs.haravan.com/docs/tutorials/authentication/authentication-and-authorization/)
- [Haravan Orders API](https://docs.haravan.com/docs/omni-apis/orders/)
- [Haravan API Rate Limits](https://docs.haravan.com/docs/omni-apis/api-call-limit/)
- [Haravan Webhooks](https://docs.haravan.com/docs/tutorials/webhooks/)
- [SePay Webhooks Integration](https://developer.sepay.vn/en/sepay-webhooks/tich-hop-webhook)
- [SePay Developer Portal](https://developer.sepay.vn/en)
- [Zalo OA Documentation (A4B)](https://docs.a4b.vn/xbot/features/communication-channels/zalo-oa)
- [Zalo OA Pricing](https://zalo.solutions/oa/pricing)
- [Zalo Chatbot Guide (NOKASOFT)](https://nokasoft.com/how-to-integrate-an-ai-chatbot-with-zalo-oa-a-complete-guide/)
