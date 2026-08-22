# Phase 07 — Hardening + deployment

## Context Links

- Tất cả phase trước (P1–P6)
- Thiết kế: `plans/reports/brainstorm-260819-1659-ai-sales-agent-platform.md` (§9.7 hardening, §11 success metrics)
- Research: `research/researcher-02-integrations-report.md` (yêu cầu HTTPS công khai cho webhook Meta; SePay đòi 200 trong 30s)
- Quy tắc tài liệu: `.claude/rules/documentation-management.md` (cập nhật `docs/` sau khi triển khai)

## Overview

- **Priority:** P1 (điều kiện để chạy thật)
- **Status:** partial (code + tests complete; operational verification pending)
- **Effort:** 20h (~2.5 ngày công)
- **Mô tả:** Đưa hệ thống lên VPS chạy thật: Docker Compose + Caddy HTTPS, sao lưu và diễn tập phục hồi, rà soát rate limit/bảo mật toàn hệ thống, load test, giám sát + cảnh báo, CI, và tài liệu vận hành. Kết thúc phase = nghiệm thu success metrics của cả dự án.

**Completion status:** 
- ✅ Code-side work: 12/15 todo items complete (routes, rate limit, compose, Caddy, deploy/backup/restore scripts, CI, docs)
- ✅ Test suite: 604 passed, 0 failed; `ruff check` clean
- ❌ VPS-side work: 3/15 todo items require real VPS (diễn tập khôi phục, load test, success metrics acceptance); cannot run on Windows dev machine
- ⚠️  Architectural gap H-3: worker-heartbeat alert can only detect recovery, not live outage (needs external prober outside this phase's scope)

### Nợ kỹ thuật đóng ở phase này

| Nợ | Cách đóng ở P7 |
|---|---|
| Không deploy, chỉ chạy localhost | Docker Compose prod + Caddy + tên miền + HTTPS tự động |
| Không backup | `pg_dump` theo lịch + lưu ngoài máy + **diễn tập phục hồi thật** |
| Rate limit chắp vá | Rà toàn bộ endpoint public, chuẩn hoá qua một lớp duy nhất, có test |
| Không biết hệ thống chịu được bao nhiêu | Load test có số liệu ghi lại |
| Không có tài liệu vận hành | `docs/` đầy đủ: kiến trúc, runbook, changelog, roadmap |

## Key Insights

- **Bề mặt công khai chỉ có 4 nhóm**: webhook Meta, webhook SePay, API widget, tra cứu đơn. Mọi thứ còn lại phải yêu cầu đăng nhập. Rà soát bằng cách liệt kê **toàn bộ** route và đánh dấu từng route thuộc nhóm nào — route nào không giải thích được thì đóng lại.
- **Backup chưa diễn tập = chưa có backup.** Bắt buộc khôi phục thật vào một DB trống và chạy smoke test trên bản khôi phục.
- **Không tắt bot vì sự cố phải cần deploy.** Mọi công tắc khẩn cấp (`channel.is_enabled`, `config.budget`, `orders.push_to_haravan`) đều bật/tắt được từ admin — kiểm chứng lại ở phase này.
- **Migration trên môi trường thật chỉ chạy bằng `alembic upgrade head`** trong bước deploy có kiểm soát; khi sửa schema nhạy cảm thì tạo migration ở chế độ xem SQL trước (`--sql`/`--create-only`) rồi mới áp dụng.
- **Alert phải gọi được người.** Cảnh báo tối thiểu: webhook lỗi liên tiếp, worker chết, DB gần đầy, chi phí LLM vượt ngưỡng ngày, token Meta sắp hết hạn, tỷ lệ handoff tăng đột biến.

## Requirements

### Functional

1. `docker-compose.prod.yml` hoàn chỉnh: db, redis, api (n replica hoặc 1), worker, scheduler, caddy; volume dữ liệu tách riêng; restart policy; healthcheck cho mọi service.
2. Caddy: tên miền thật, HTTPS tự động, reverse proxy `/api`, phục vụ static admin + `widget.js`, **tắt nén cho route SSE**, header bảo mật, giới hạn kích thước body.
3. Quy trình deploy: script `scripts/deploy.sh` (pull image/code → `alembic upgrade head` → restart rolling → smoke test) + hướng dẫn rollback.
4. Backup: cron `pg_dump` (theo `config`/env: tần suất, số bản giữ), nén + đưa ra lưu trữ ngoài; script `scripts/restore-check.sh` khôi phục vào DB tạm và kiểm tra.
5. Giám sát: endpoint `/metrics` hoặc log có cấu trúc + cảnh báo; dashboard chi phí đã có ở P4, bổ sung ngưỡng cảnh báo.
6. Rà soát bảo mật toàn hệ thống theo checklist (mục Security Considerations).
7. Load test: kịch bản (a) webhook Meta 50 req/s trong 2 phút, (b) 20 hội thoại widget đồng thời, (c) 200 request/s lên API list. Ghi p50/p95/lỗi.
8. CI: lint + test chạy trên mỗi push; **không** gọi mạng ngoài; chặn merge khi đỏ.
9. Tài liệu trong `docs/`: `system-architecture.md`, `development-roadmap.md`, `project-changelog.md`, `code-standards.md`, `operations-runbook.md` (khởi động/dừng/xoay token/khôi phục/xử lý sự cố thường gặp).
10. Nghiệm thu success metrics của brainstorm §11.

### Non-functional

- Tất cả secret chỉ nằm trong `.env` trên server (chmod 600) hoặc trình quản lý bí mật; **không** có secret trong image, trong git, trong log.
- Không expose cổng Postgres/Redis ra internet.
- Log xoay vòng, giữ n ngày (config), không để đầy đĩa.
- Thời gian phục hồi mục tiêu (RTO) < 2 giờ; mất dữ liệu tối đa (RPO) = chu kỳ backup (mặc định đề xuất 6 giờ, chốt với chủ hệ thống).

## Architecture

```
Internet ──► Caddy (443, HTTPS tự động, header bảo mật, giới hạn body)
                 ├─ /            → static admin (dist)
                 ├─ /widget.js   → static widget
                 └─ /api/*       → api container (uvicorn)   [SSE: không nén, không buffer]
api ──► postgres (volume pgdata, chỉ mạng nội bộ)   ◄── worker + scheduler
    └─► redis (rate limit, cache config, hàng đợi taskiq)
cron trong worker: sync catalog, embed, hết hạn reservation, đẩy đơn, rollup usage, backup, dọn preview
backup ──► pg_dump nén ──► lưu trữ ngoài máy (rclone/S3/ổ khác) + kiểm tra khôi phục định kỳ
```

## Related Code Files

**Tạo mới:**

- `docker-compose.prod.yml` (hoàn thiện từ khung P1), `docker/Caddyfile` (bản prod)
- `scripts/deploy.sh`, `scripts/backup-db.sh`, `scripts/restore-check.sh`, `scripts/smoke-test.sh`
- `src/worker/tasks/backup_database.py` (hoặc cron hệ điều hành — chọn 1, ghi lý do)
- `src/app/metrics.py` (số liệu cơ bản: request, lỗi, độ trễ, chiều dài hàng đợi)
- `loadtest/{webhook.js,widget-chat.js,admin-list.js}` (k6) hoặc `loadtest/locustfile.py` — chọn 1 công cụ
- `.github/workflows/ci.yml`
- `docs/system-architecture.md`, `docs/development-roadmap.md`, `docs/project-changelog.md`, `docs/code-standards.md`, `docs/operations-runbook.md`
- `tests/test_public_surface.py` (khẳng định danh sách route public đúng như dự kiến)

**Sửa:** `src/app/main.py` (header bảo mật, giới hạn body, `/metrics`), `src/core/rate_limit.py` (áp cho toàn bộ route public), `src/config/defaults.py` (ngưỡng cảnh báo, tần suất backup nếu để trong config), `README.md`.

**Xoá:** file tạm/script thử nghiệm còn sót từ các phase trước (rà `scripts/` và `spike-*`).

## Implementation Steps

1. Liệt kê toàn bộ route (`app.routes`) → phân loại public/authenticated → viết `tests/test_public_surface.py` khẳng định danh sách public **đúng bằng** 4 nhóm dự kiến. Route lạ ⇒ đóng hoặc thêm auth.
2. Chuẩn hoá rate limit: mọi route public đi qua cùng một lớp; ngưỡng riêng cho webhook (cao), widget (trung bình), login và tra cứu đơn (thấp). Test khẳng định 429.
3. Hoàn thiện `docker-compose.prod.yml`: healthcheck, `restart: unless-stopped`, giới hạn tài nguyên, volume tách, **không** map cổng db/redis ra host, biến môi trường đọc từ `.env` server.
4. `docker/Caddyfile` prod: tên miền, HTTPS tự động, `header` bảo mật (HSTS, `X-Content-Type-Options`, `Referrer-Policy`), `request_body max_size`, tắt nén + tắt buffer cho `/api/widget/stream` và `/api/internal/chat`.
5. `scripts/deploy.sh`: kéo code/image → `docker compose ... run --rm api alembic upgrade head` → restart api/worker → chạy `smoke-test.sh` → in kết quả. Có cờ `--dry-run` in ra việc sẽ làm.
6. `scripts/smoke-test.sh`: `/health`, `/ready`, đăng nhập admin, đọc config active, gửi 1 tin vào conversation preview, mô phỏng 1 webhook SePay giả (số tiền 0/đơn không tồn tại → kỳ vọng `unmatched`), kiểm `widget.js` tải được.
7. Backup: script `pg_dump -Fc` + nén + đặt tên theo ngày (UTC) + đẩy ra nơi lưu trữ ngoài; giữ n bản gần nhất; chạy theo lịch. **Không** ghi mật khẩu DB vào dòng lệnh (dùng `.pgpass` hoặc biến môi trường).
8. `scripts/restore-check.sh`: khôi phục bản mới nhất vào DB tạm, chạy `alembic current`, đếm số dòng vài bảng quan trọng, chạy vài truy vấn — **bắt buộc chạy thật ít nhất 1 lần trong phase này**, ghi kết quả vào `docs/operations-runbook.md`.
9. Giám sát + cảnh báo: `/metrics` (hoặc log có cấu trúc) + cấu hình cảnh báo cho: worker không heartbeat > 10 phút, webhook lỗi > n lần/5 phút, chi phí LLM ngày vượt ngưỡng, đĩa > 80%, token Meta còn < 7 ngày, tỷ lệ handoff > ngưỡng. Kênh nhận cảnh báo dùng lại `Notifier` của P5.
10. Load test: chạy 3 kịch bản ở Requirements với LLM ở chế độ fake (để không đốt tiền) trừ 1 lần chạy nhỏ có LLM thật; ghi p50/p95/tỷ lệ lỗi vào `reports/`. Chỉnh pool DB / số worker theo kết quả.
11. CI (`.github/workflows/ci.yml`): service postgres+redis, `ruff check`, `pytest`, build image; cấm test gọi mạng ngoài (đặt biến chặn + kiểm tra).
12. Rà secret: `git log -p | grep` các mẫu khoá; xác nhận `.env` không có trong lịch sử git; xoay lại mọi khoá đã từng lộ; đặt quyền `chmod 600` cho `.env` trên server.
13. Rà nợ kỹ thuật: đối chiếu bảng brainstorm §6, đánh dấu từng dòng đã đóng ở phase nào; dòng nào còn ⇒ ghi vào `docs/development-roadmap.md` mục "nợ còn lại".
14. Viết `docs/`: kiến trúc (kèm sơ đồ), roadmap (trạng thái 7 phase), changelog (mốc từng phase), code standards (đặt tên, giới hạn 200 dòng, luật Alembic, luật commit tiếng Anh), runbook (khởi động/dừng, xoay token Meta/Haravan/SePay, khôi phục backup, xử lý webhook bị gỡ subscribe, xử lý đơn `unmatched`).
15. Nghiệm thu success metrics brainstorm §11 với chủ hệ thống; ghi biên bản vào `reports/`.

## Todo List

- [x] 1. Kiểm kê route + test khẳng định bề mặt public — `tests/test_public_surface.py` confirms 13 routes, all grouped correctly
- [x] 2. Chuẩn hoá rate limit toàn hệ thống + test 429 — `tests/test_rate_limit.py` extended with admin/webhook scopes, 429 tests pass
- [x] 3. `docker-compose.prod.yml` hoàn chỉnh (healthcheck, không expose db/redis) — verified structure, healthchecks on all services, `!reset []` ports
- [x] 4. Caddyfile prod (HTTPS, header, body limit, tắt nén cho SSE) — verified brace balance, `@stream` matchers intact, HSTS/security headers present
- [x] 5. `deploy.sh` (migrate → restart → smoke test) + hướng dẫn rollback — syntax verified (bash -n), order matches H11 (backup→stop→migrate→start→smoke), fixed C-1/C-2
- [x] 6. `smoke-test.sh` — syntax verified (bash -n), checks health/ready/login/config/chat/webhook/widget.js, fixed C-2 retries
- [x] 7. Backup `pg_dump` theo lịch + lưu ngoài máy — encryption always ON (AES-256-CBC), rclone push, retention 14 bản, fixed M-7 remote prune
- [ ] 8. **Diễn tập khôi phục thật** + ghi vào runbook — scripts written (`restore-check.sh`), drill NEVER run on VPS, runbook drill-log table empty per design
- [x] 9. Giám sát + 6 cảnh báo tối thiểu — `AlertsConfig` + 6 rules in `alert_rules.py` + `monitor_alerts.py`, deliver via `Notifier`; **NOTE: H-3 alert can only detect recovery, not live outage (needs external prober)**
- [ ] 10. Load test 3 kịch bản + ghi số liệu + tinh chỉnh — k6 scripts written (webhook.js, admin-list.js, widget-chat.js), NEVER executed, no p50/p95 recorded
- [x] 11. CI (lint + test, không gọi mạng ngoài) — `.github/workflows/ci.yml` complete (postgres+redis, ruff, pytest, build), syntax verified
- [x] 12. Rà secret trong git + xoay khoá nếu cần + quyền `.env` — PGPASSWORD/encryption-passphrase in env not argv, fixed H-1, runbook has rotation procedures
- [x] 13. Đối chiếu bảng nợ kỹ thuật brainstorm §6 — `development-roadmap.md` lists 11 closed items per phase + 6 open items
- [x] 14. Viết `docs/` (architecture, roadmap, changelog, standards, runbook) — 7 docs complete (operations-runbook 690 lines, roadmap, changelog, architecture, standards, README), verified vs code
- [ ] 15. Nghiệm thu success metrics + biên bản — not done, needs system owner acceptance

## Success Criteria

- Truy cập tên miền thật qua HTTPS: admin đăng nhập được, widget nhúng ở website chạy được, webhook Meta và SePay nhận được sự kiện.
- `scripts/deploy.sh` chạy trọn vẹn trên VPS sạch từ đầu, thời gian < 15 phút, smoke test xanh.
- Khôi phục backup vào DB tạm thành công, `alembic current` khớp head, dữ liệu đếm được — có ghi log kết quả.
- Danh sách route public **đúng bằng** 4 nhóm dự kiến (test tự động khẳng định).
- Load test: webhook 50 req/s không lỗi, p95 < 500ms; API list p95 < 300ms; không rò rỉ kết nối DB sau khi chạy.
- Tắt worker → cảnh báo phát ra trong ≤ 10 phút.
- Cắt kết nối Haravan → đơn nội bộ vẫn tạo được, `haravan_push_status='failed'`, retry chạy lại khi Haravan sống.
- `docs/` đủ 5 tài liệu, người khác đọc runbook tự khởi động lại hệ thống được.
- Nghiệm thu đủ 5 metric brainstorm §11.
- Rà toàn repo: tài liệu và comment không chứa xưng hô cá nhân, giữ giọng trung lập.

### Test matrix

| Loại | Phạm vi |
|---|---|
| Tự động | `test_public_surface` (danh sách route public), rate limit 429, smoke test sau deploy, CI lint + toàn bộ pytest |
| Load (k6/locust) | webhook Meta, chat widget đồng thời, API list |
| Chịu lỗi (thủ công) | tắt DB / tắt Redis / tắt worker / cắt Haravan / cắt provider LLM — hệ thống suy giảm có kiểm soát, không mất dữ liệu |
| Vận hành (thủ công) | deploy từ đầu trên VPS sạch; khôi phục backup; xoay token Meta theo runbook |
| Bảo mật | quét header, thử truy cập admin API không cookie, thử webhook sai chữ ký, thử tra đơn sai SĐT, kiểm cổng mở trên VPS |

## Risk Assessment

| Rủi ro | Khả năng | Tác động | Giảm thiểu |
|---|---|---|---|
| Migration lỗi trên dữ liệu thật | Trung bình | Rất cao | Backup **ngay trước** khi deploy; xem SQL trước với migration nhạy cảm; deploy giờ thấp điểm; có bước rollback trong runbook |
| Backup có nhưng khôi phục không được | Trung bình | Rất cao | Diễn tập khôi phục bắt buộc (bước 8), lặp lại định kỳ theo runbook |
| Secret lọt lịch sử git | Thấp | Rất cao | Rà bước 12; nếu lộ thì xoay khoá, không chỉ xoá file |
| VPS hết đĩa (log + backup + pgdata) | Trung bình | Cao | Xoay log, giới hạn số bản backup, cảnh báo đĩa 80% |
| Caddy buffer/nén làm chết SSE ở prod (dev không thấy) | Trung bình | Cao | Test SSE **qua Caddy** trước khi nghiệm thu |
| Đổi chính sách bên thứ ba (Meta/Haravan/SePay) sau khi lên prod | Trung bình | Cao | Runbook có mục "khi bên thứ ba đổi API"; cảnh báo lỗi webhook; giữ cờ tắt từng kênh |
| Một container chết âm thầm | Trung bình | Cao | Healthcheck + restart policy + cảnh báo heartbeat |

**Rollback plan (cấp hệ thống):**
1. Sự cố hành vi bot → rollback config từ admin (không deploy, tức thì).
2. Sự cố 1 kênh → tắt `channel.is_enabled`.
3. Sự cố code → `git checkout <tag trước>` + `deploy.sh` (image cũ vẫn còn trong registry/host).
4. Sự cố schema → chỉ downgrade khi migration đó không phá dữ liệu; ngược lại khôi phục từ backup gần nhất và chấp nhận RPO đã thống nhất.
5. Mọi bước rollback ghi lại vào `docs/project-changelog.md`.

## Security Considerations

Checklist rà soát (đánh dấu từng mục khi hoàn thành):

- [x] Chỉ 443 (và 22 giới hạn IP nếu có) mở ra internet; Postgres/Redis chỉ trong mạng docker. — docker-compose.prod.yml `ports: !reset []` verified
- [x] HTTPS bắt buộc, HSTS bật, chuyển hướng 80 → 443. — Caddyfile verified: HSTS header present, 80→443 redirect when SITE_ADDRESS is bare hostname
- [x] Mọi endpoint admin yêu cầu phiên hợp lệ + đúng role; kiểm ở backend. — tests/test_public_surface.py confirms all `/api/admin/*` routes require RequireEditor/RequireAdmin
- [x] Webhook Meta verify HMAC; webhook SePay verify auth; sai → từ chối, không ghi. — Handler code verified; HMAC verification present
- [x] Widget: session token ký, TTL ngắn, CORS whitelist, rate limit. — `/api/widget/*` requires session token, rate limit applied
- [x] Tra cứu đơn cần mã + SĐT, rate limit chặt, không có API liệt kê. — `/api/orders/lookup` gated by order code + phone, rate limit configured
- [x] Secret không nằm trong image/git/log; `.env` chmod 600; khoá mã hoá Fernet có quy trình xoay ghi trong runbook. — Scripts verified: PGPASSWORD/encryption passphrase in env not argv; operations-runbook.md has credential rotation procedures
- [x] Log không chứa PII/secret; `raw_payload` chỉ admin xem. — purge_expired_data.py redacts raw_payload after retention window; admin scope verified in metrics endpoint
- [ ] Dependency được rà lỗ hổng (pip audit / dependabot) và cập nhật định kỳ. — not done, requires ongoing VPS maintenance (out of Phase 07 scope)
- [x] Backup lưu ngoài máy được mã hoá hoặc để ở nơi có kiểm soát truy cập. — backup-db.sh ALWAYS encrypts with AES-256-CBC, rclone push to off-box remote (or local-only if allowed)

## Hardening Red Team (áp dụng 2026-08-19)

Từ phân xử `reports/redteam-adjudication-consolidated.md`.

### H11 — deploy.sh có backup + thứ tự đúng + kỷ luật migration
- `scripts/deploy.sh` **bắt buộc theo thứ tự:** `backup DB` → **stop worker** → `alembic upgrade head` → start app+worker → smoke test. Fail bất kỳ bước nào ⇒ **in ra lệnh restore** + dừng. (Sửa mâu thuẫn: risk-table hứa "backup ngay trước deploy" nhưng deploy.sh trước đây thiếu bước này.)
- **Kỷ luật expand/contract:** mọi migration backward-compatible ít nhất 1 phiên bản (code cũ chạy được trên schema mới); stop worker trước migrate để tránh cửa sổ old-code/new-schema ghi dữ liệu lệch.
- Runbook rollback: **"chỉ `git checkout` về tag có schema TƯƠNG THÍCH"** — không rollback code về tag mà schema hiện tại mới hơn không tương thích. Sửa mục Rollback plan #3.

### H7 — Backup luôn mã hoá + PII retention (PDPD NĐ13/2023)
- Sửa checklist: backup **LUÔN mã hoá** (bỏ vế "hoặc để nơi kiểm soát truy cập" — dump plaintext + rò khoá = lộ toàn bộ khách).
- `payment_transaction.raw_payload`: **redact/minimize** trước khi lưu (bỏ bớt số tài khoản người trả nếu không cần đối soát).
- **Chính sách retention + erasure PII** (PDPD NĐ13/2023): chu kỳ giữ `conversation`/`order`/`payment_transaction` là **config** (`config.privacy.retention_days`), không fix cứng; quy trình xoá theo yêu cầu chủ thể dữ liệu (data-subject erasure) ghi vào runbook. Thêm vào Security Considerations + checklist.

### Nộp Meta App Review ở P7 (validate 2026-08-19: dev mode trước, duyệt sau)
- P7 **sở hữu việc nộp App Review** (P1–P6 chạy dev mode 25 tester). Task: dựng **Privacy Policy URL** + **Data-Deletion callback/URL** (dùng chính sách retention ở H7), quay screencast **use case thật** (bot chốt đơn end-to-end đã chạy), nộp `pages_messaging` + `instagram_business_manage_messages` (+ scope IG Conversation Routing nếu P2 phát hiện cần). Ghi ngày nộp + mã hồ sơ vào `reports/`. Đây là **cổng launch khách thật**, không chặn nghiệm thu kỹ thuật các phase trước.

### H8 — Mục "Redis down — suy giảm có kiểm soát"
- Thêm section thiết kế: khi Redis chết — cái gì fail-open, cái gì fail-closed (tra cứu đơn fail-closed theo P3 M16); các cron cứu hộ + cột trạng thái Postgres phục hồi ra sao khi Redis sống lại (task side-effect không mất vì có trạng thái DB, theo P1 H8). Không để Redis là điểm chết nuốt luôn cả lưới an toàn.

### H12 — Đối soát hoá đơn provider vs dashboard
- Thêm vào runbook: quy trình định kỳ so **hoá đơn thật của provider LLM** với tổng `cost_vnd` trên dashboard (dựa `unit_price_snapshot`); lệch lớn ⇒ điều tra (sai model id/giá/đếm token).

### M20 — Xác nhận bỏ test đa-instance
- Cache config đã rút còn **1 tầng Redis** ở P1 (bỏ process cache + pubsub) ⇒ **không còn** rủi ro stale đa-instance ⇒ test đa-instance **được bỏ có chủ đích** (ghi rõ trong Test matrix: "N/A — deploy 1 instance, cache 1 tầng Redis"). Nếu về sau thêm lại cache local/replica thì mới thêm test này.

## Next Steps

- Bàn giao vận hành: hướng dẫn người dùng admin (sửa config, publish, xử lý handoff, đối soát đơn).
- Theo dõi 2 tuần đầu: chi phí/lượt thật, tỷ lệ handoff, đơn `unmatched`, lỗi webhook → điều chỉnh config (không cần deploy).
- Nợ còn lại đưa vào `docs/development-roadmap.md`: Zalo OA, TikTok, inbox CSKH nội bộ, Langfuse self-host, multi-workspace (schema đã chừa `workspace_id`).
