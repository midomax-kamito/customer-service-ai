# Quy ước mã & tiêu chuẩn kỹ thuật

Codebase tuân theo các quy ước sau để đảm bảo tính nhất quán, bảo mật, và dễ bảo trì.

## Backend (Python + FastAPI)

### Cấu trúc tệp

**Quy ước:**
- Kebab-case cho tên tệp: `scenario_runner.py`, `few_shot_service.py`, `adapter_registry.py`
- Một module = một trách nhiệm
- Tối đa 200 dòng/tệp (chia nhỏ nếu quá)

**Ví dụ cấu trúc:**
```python
# scenario_runner.py
"""Run scenario: simulate customer + answer with real bot."""

from typing import AsyncIterator

class ScenarioRunner:
    """Scenario execution engine."""
    
    async def run(self, scenario: Scenario) -> RunResult:
        """Execute scenario with token + cost tracking."""
        pass

async def run_scenario(scenario: Scenario, config: Config) -> RunResult:
    """Convenience function."""
    runner = ScenarioRunner(config)
    return await runner.run(scenario)
```

### Mô hình dữ liệu (Pydantic)

**Request/response schemas:**
- Mọi route phải có `Request` (hoặc `Query`) + `Response` model
- `Response` là dict có `error` hoặc dữ liệu
- Validation: `Field(..., ge=0, le=1)`, custom `@field_validator`
- Đừng để Pydantic lỗi mặc định đi qua → xử lý ở `_serialisable_errors`

```python
from pydantic import BaseModel, Field, field_validator

class CreateScenarioRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    goal: str = Field(..., min_length=5)
    budget_tokens: int = Field(50_000, ge=1000)
    
    @field_validator("name")
    def name_must_be_unique(cls, v):
        # Check DB, raise ValueError if duplicate
        if scenario_exists(v):
            raise ValueError("scenario name already exists")
        return v

class ScenarioResponse(BaseModel):
    id: int
    name: str
    status: Literal["draft", "published"]
    created_at: datetime
```

### ORM (SQLAlchemy)

**Quy ước:**
- Mọi bảng có `created_at` + `updated_at` (TIMESTAMPTZ)
- Khóa ngoài: `FK` + `cascade` tuỳ logic (thường SET NULL hoặc RESTRICT)
- Index: tạo tay nếu Alembic không hiểu (ví dụ: HNSW, partial index)

```python
from sqlalchemy import Column, DateTime, ForeignKey, String, func, Index
from datetime import datetime

class ScenarioRun(Base):
    __tablename__ = "scenario_run"
    
    id = Column(Integer, primary_key=True)
    scenario_id = Column(Integer, ForeignKey("scenario.id", ondelete="CASCADE"), nullable=False)
    config_version_id = Column(Integer, ForeignKey("agent_config_version.id", ondelete="RESTRICT"))
    
    status = Column(String(20), nullable=False, default="running")  # Literal type
    tokens_used = Column(Integer, nullable=False, default=0)
    cost_vnd = Column(Float, nullable=False, default=0.0)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    
    __table_args__ = (
        Index("idx_scenario_run_status", "status"),
        Index("idx_scenario_run_created", "created_at"),
    )
```

### Service layer

**Quy ước:**
- Service = business logic, không HTTP (dùng ở orchestrator, worker, admin API)
- Nhận `Session` làm tham số dependency
- Return domain object hoặc error (AppError)
- Không hardcode giá trị — đọc từ config

```python
from sqlalchemy.orm import Session
from src.core.errors import NotFoundError, ConflictError

class ScenarioService:
    """Scenario CRUD + publish logic."""
    
    async def create(
        self,
        db: Session,
        workspace_id: int,
        req: CreateScenarioRequest,
    ) -> Scenario:
        """Create draft scenario."""
        # Check unique by name
        existing = db.query(Scenario).filter_by(
            workspace_id=workspace_id,
            name=req.name,
        ).first()
        if existing:
            raise ConflictError(f"Scenario '{req.name}' already exists")
        
        scenario = Scenario(
            workspace_id=workspace_id,
            name=req.name,
            goal=req.goal,
            is_published=False,
        )
        db.add(scenario)
        db.commit()
        db.refresh(scenario)
        return scenario
    
    async def publish(
        self,
        db: Session,
        scenario_id: int,
        acknowledge_config_mismatch: bool = False,
    ) -> Scenario:
        """Publish draft → check config → update published_at."""
        scenario = db.query(Scenario).get(scenario_id)
        if not scenario:
            raise NotFoundError()
        
        if scenario.is_published:
            raise ConflictError("Already published")
        
        # Check config
        current_config = await get_current_config(db, scenario.workspace_id)
        if scenario.config_snapshot != current_config.payload:
            if not acknowledge_config_mismatch:
                raise ConflictError(
                    "Config has changed. Set acknowledge_config_mismatch=True to override."
                )
        
        scenario.is_published = True
        scenario.published_at = datetime.now(timezone.utc)
        db.commit()
        return scenario
```

### Router (FastAPI)

**Quy ước:**
- Route = HTTP handler, gọi service
- Path: kebab-case (`/api/admin/training/scenarios`)
- Phương thức: REST pattern (GET list, POST create, PATCH update, DELETE delete)
- Phân trang: `limit` (default 20, max 100), `offset`
- Sort: whitelist columns (chặn injection)
- Auth: `Depends(require_admin)` hoặc `Depends(require_editor)`

```python
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

router = APIRouter(prefix="/api/admin/training", tags=["training"])

@router.get("/scenarios")
async def list_scenarios(
    db: Session = Depends(get_db),
    auth: Auth = Depends(require_admin),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    status: str = Query(None),  # "draft" | "published" | None (both)
):
    """List scenarios for workspace."""
    query = db.query(Scenario).filter_by(workspace_id=auth.workspace_id)
    
    if status:
        query = query.filter_by(is_published=(status == "published"))
    
    total = query.count()
    items = query.order_by(Scenario.created_at.desc()).limit(limit).offset(offset).all()
    
    return {
        "total": total,
        "items": [ScenarioResponse.from_orm(s) for s in items],
    }

@router.post("/scenarios")
async def create_scenario(
    req: CreateScenarioRequest,
    db: Session = Depends(get_db),
    auth: Auth = Depends(require_admin),
):
    """Create draft scenario."""
    service = ScenarioService()
    scenario = await service.create(db, auth.workspace_id, req)
    return ScenarioResponse.from_orm(scenario)

@router.post("/scenarios/{scenario_id}/publish")
async def publish_scenario(
    scenario_id: int,
    req: PublishRequest,
    db: Session = Depends(get_db),
    auth: Auth = Depends(require_admin),
):
    """Publish scenario (config check + acknowledge)."""
    service = ScenarioService()
    scenario = await service.publish(
        db,
        scenario_id,
        acknowledge_config_mismatch=req.acknowledge_config_mismatch,
    )
    return ScenarioResponse.from_orm(scenario)
```

### Async/await

**Quy ước:**
- IO-bound = `async` (DB, HTTP, S3, Redis)
- CPU-bound = sync (JSON parse, embedding similarity, assertion check)
- Orchestrator = fully async (stream LLM tokens)
- Worker task = async

```python
# Async: DB, HTTP
async def orchestrate(
    conversation: Conversation,
    user_message: str,
    config_version: ConfigVersion,
) -> AsyncIterator[Event]:
    # DB call
    context = await rag.search(user_message)
    
    # LLM stream
    async for token in llm.stream(prompt):
        yield Event(type="token", data=token)

# Sync: parse, assertion, embedding distance
def check_reply_contains(conversation: Conversation, text: str) -> bool:
    """Pure logic — no await."""
    last_message = conversation.messages[-1]
    return text.lower() in last_message.content.lower()
```

### Error handling

**Quy ước:**
- Kế thừa từ `AppError` cho domain errors
- Status code: 4xx (client), 5xx (server)
- Không log sensitive data (PII, tokens, passwords)
- Validation error: lọc bỏ `ctx` + `input`

```python
from src.core.errors import AppError

class ScenarioNotFoundError(AppError):
    def __init__(self, scenario_id: int):
        super().__init__(
            code="scenario_not_found",
            message=f"Scenario {scenario_id} does not exist",
            status_code=404,
        )

class ConfigMismatchError(AppError):
    def __init__(self, message: str):
        super().__init__(
            code="config_mismatch",
            message=message,
            status_code=422,
        )

# Use
scenario = db.query(Scenario).get(scenario_id)
if not scenario:
    raise ScenarioNotFoundError(scenario_id)
```

### Logging

**Quy ước:**
- Log level: `debug` (info, exception), `warning` (issue nhưng không fatal), `error` (fatal)
- Không log full payload nếu chứa credential
- Không log nội dung tin khách (PII)

```python
import logging

logger = logging.getLogger(__name__)

def verify_signature(raw_body: bytes, signature: str, secret: str) -> bool:
    expected = compute_hmac(raw_body, secret)
    if not constant_time_compare(expected, signature):
        logger.warning(f"Invalid webhook signature (last 4 chars: {signature[-4:]})")
        return False
    return True

async def run_scenario(scenario_id: int):
    try:
        result = await runner.run(scenario)
        logger.info(f"Scenario {scenario_id} completed: {result.status}")
    except Exception as e:
        logger.exception(f"Scenario {scenario_id} failed", exc_info=e)
        raise
```

---

## Frontend (React + TypeScript)

### Cấu trúc tệp

**Quy ước:**
- Kebab-case cho tệp: `scenario-runner.tsx`, `training-page.tsx`
- Component = directory với `index.tsx` + `*.tsx` (nếu lớn)
- Hooks = `use-*.ts` trong `lib/`

```
admin/src/
├── pages/
│   └── training/
│       ├── index.tsx           # Main page
│       ├── scenarios-tab.tsx
│       ├── runs-tab.tsx
│       └── few-shot-tab.tsx
├── components/
│   ├── scenario-form/
│   │   ├── index.tsx
│   │   └── assertion-editor.tsx
│   └── run-result-viewer.tsx
└── lib/
    ├── use-scenarios.ts        # Query hook
    └── scenario-types.ts       # TypeScript types
```

### TypeScript

**Quy ước:**
- Strict mode: `"strict": true`
- No `any`: dùng `unknown` hoặc `object` nếu thật sự không biết
- Discriminated union cho state: `{ status: "loading" } | { status: "success", data: T } | ...`
- Enums: chỉ dùng `as const` object, không `enum`

```typescript
// Type definitions
export type ScenarioStatus = "draft" | "published";

export interface Scenario {
  id: number;
  name: string;
  goal: string;
  status: ScenarioStatus;
  createdAt: string;
}

export type ListScenarioResponse = {
  total: number;
  items: Scenario[];
};

// Query state
type ListScenarioState = 
  | { status: "idle" }
  | { status: "loading" }
  | { status: "success"; items: Scenario[]; total: number }
  | { status: "error"; error: string };

// Component
export function ScenarioList() {
  const [state, setState] = useState<ListScenarioState>({ status: "idle" });

  useEffect(() => {
    setState({ status: "loading" });
    fetchScenarios().then(
      (data) => setState({ status: "success", items: data.items, total: data.total }),
      (err) => setState({ status: "error", error: err.message }),
    );
  }, []);

  return (
    <>
      {state.status === "loading" && <div>Loading...</div>}
      {state.status === "success" && (
        <table>
          {state.items.map((s) => (
            <tr key={s.id}>{s.name}</tr>
          ))}
        </table>
      )}
      {state.status === "error" && <div>Error: {state.error}</div>}
    </>
  );
}
```

### React Query (TanStack Query)

**Quy ước:**
- `useQuery` cho read (GET)
- `useMutation` cho write (POST, PATCH, DELETE)
- Query key: `["scenarios", workspaceId]` hoặc `["scenarios", id]`
- Invalidate on mutation: `queryClient.invalidateQueries(["scenarios"])`

```typescript
export function useScenarios(workspaceId: number) {
  return useQuery({
    queryKey: ["scenarios", workspaceId],
    queryFn: async () => {
      const res = await fetch(`/api/admin/training/scenarios?workspace_id=${workspaceId}`);
      if (!res.ok) throw new Error(await res.text());
      return res.json() as Promise<ListScenarioResponse>;
    },
  });
}

export function usePublishScenario() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (scenarioId: number) => {
      const res = await fetch(`/api/admin/training/scenarios/${scenarioId}/publish`, {
        method: "POST",
        body: JSON.stringify({ acknowledge_config_mismatch: true }),
      });
      if (!res.ok) throw new Error(await res.text());
      return res.json();
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["scenarios"] });
    },
  });
}
```

### CSS (Tailwind)

**Quy ước:**
- Utility-first: dùng `className` trực tiếp, không component CSS
- Color palette: xác định trong `tailwind.config.ts`
- Responsive: `sm:`, `md:`, `lg:` prefix
- Không hardcode màu — dùng token (e.g., `text-slate-700` thay `text-#374151`)

```tsx
// Đúng
<div className="bg-blue-50 p-4 rounded-lg border border-blue-200">
  <h2 className="text-lg font-semibold text-slate-900">Scenarios</h2>
  <table className="w-full text-sm">
    <tbody>
      {scenarios.map((s) => (
        <tr key={s.id} className="hover:bg-slate-50 transition-colors">
          <td className="py-2">{s.name}</td>
        </tr>
      ))}
    </tbody>
  </table>
</div>

// Sai — hardcode màu
<div style={{ backgroundColor: "#eff6ff", padding: "16px" }}>
```

---

## Database (PostgreSQL + Alembic)

### Migration

**Quy ước:**
- `alembic migrate` để auto-generate, rồi **review SQL tay**
- Tên: `YYYYMMDD_HHmm_descriptive_name.py`
- Luôn viết `downgrade()` (có thể là raise, nhưng phải có)
- HNSW index: viết tay vì Alembic không hiểu pgvector operator class

```python
# migrations/versions/0006_training.py

from alembic import op
import sqlalchemy as sa

def upgrade():
    # Table: scenario
    op.create_table(
        "scenario",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("workspace_id", sa.Integer, sa.ForeignKey("workspace.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("goal", sa.Text, nullable=False),
        sa.Column("is_published", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("workspace_id", "name", name="uq_scenario_name"),
    )
    op.create_index("idx_scenario_workspace", "scenario", ["workspace_id"])
    
    # Table: few_shot_example
    op.create_table(
        "few_shot_example",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("message_id", sa.Integer, sa.ForeignKey("message.id", ondelete="CASCADE"), nullable=False),
        sa.Column("embedding", sa.JSON, nullable=False),  # Vector as JSON for now
        sa.Column("text_hash", sa.String(64), nullable=False, unique=True),  # Dedup
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    
    # Manually create HNSW index (Alembic doesn't understand pgvector)
    op.execute("""
        CREATE INDEX idx_few_shot_embedding ON few_shot_example
        USING hnsw (embedding vector_cosine_ops)
        WITH (m=16, ef_construction=64)
    """)

def downgrade():
    op.drop_table("scenario")
    op.drop_table("few_shot_example")
```

### Query optimization

**Quy ước:**
- `SELECT ... FOR UPDATE` để khoá hàng (stock reservation)
- Partial index cho orphan sweep: `WHERE column IS NULL`
- Join vs. subquery: profile, không đoán

```python
# Stock reservation — khoá hàng theo thứ tự để tránh deadlock
def reserve_stock(db: Session, variant_id: int, quantity: int):
    variant = db.query(ProductVariant).with_for_update().filter_by(id=variant_id).first()
    
    available = (
        variant.stock_quantity  # Haravan
        - db.query(func.sum(StockReservation.quantity))
          .filter(StockReservation.variant_id=variant_id, StockReservation.committed=True)
          .scalar() or 0
    )
    
    if available < quantity:
        raise ConflictError("Insufficient stock")
    
    reservation = StockReservation(variant_id=variant_id, quantity=quantity)
    db.add(reservation)
    db.commit()

# Orphan sweep — partial index
# CREATE INDEX idx_inbound_event_orphan ON inbound_event(id) WHERE message_id IS NULL
orphans = db.query(InboundEvent).filter(InboundEvent.message_id.is_(None)).all()
```

---

## Testing

### Pytest

**Quy ước:**
- Tệp: `test_*.py`
- Fixture: `conftest.py` shared, `pytest.mark.usefixtures`
- Mock: `unittest.mock` hoặc `pytest-mock`
- No real HTTP/LLM calls: mock hoặc use `FunctionModel`

```python
# tests/test_scenario_runner.py

import pytest
from unittest.mock import AsyncMock, patch
from src.training.scenario_runner import ScenarioRunner

@pytest.fixture
def mock_llm():
    """Mock LLM for deterministic tests."""
    model = AsyncMock()
    model.generate_text.return_value = "Order confirmed."
    return model

@pytest.mark.asyncio
async def test_scenario_run_success(mock_llm):
    runner = ScenarioRunner(config=Config(), llm=mock_llm)
    
    result = await runner.run(scenario=Scenario(
        name="Happy path",
        goal="Customer orders product",
        assertions=[
            AssertionConfig(name="order_created"),
            AssertionConfig(name="reply_contains", args={"text": "confirmed"}),
        ],
    ))
    
    assert result.status == "passed"
    assert mock_llm.generate_text.called

@pytest.mark.asyncio
async def test_scenario_abort_budget_exceeded(mock_llm):
    """Scenario aborts when token budget exceeded."""
    config = Config(training=TrainingConfig(scenario_budget_tokens=100))
    
    # Mock LLM to consume lots of tokens
    mock_llm.generate_text.return_value = "x" * 1000  # Very long response
    
    runner = ScenarioRunner(config=config, llm=mock_llm)
    result = await runner.run(scenario=Scenario(...))
    
    assert result.status == "aborted_budget"
```

### Coverage

**Quy ước:**
- Target: 80%+ (mã mới phải có test)
- Branch coverage: test both true/false paths
- Error cases: mock lỗi + assert handling

```bash
# Run with coverage report
pytest --cov=src --cov-report=html tests/

# View
open htmlcov/index.html
```

---

## Deployment & DevOps

### Environment variables

**Quy ước:**
- `.env.example` committed (template, không có giá trị)
- `.env` local only (gitignore)
- Thay đổi schema → update `.env.example` + comment giá trị

**Ví dụ:**
```bash
# .env.example
# Database
DATABASE_URL=postgresql://localhost/customer_service_ai_dev

# LLM
GOOGLE_API_KEY=<your-api-key>
LLM_MODEL=gemini-3.7-flash

# Training
TRAINING_SCENARIO_BUDGET_TOKENS=50000
SANDBOX_DAILY_TOKEN_BUDGET=3000000
```

### Docker

**Quy ước:**
- Riêng Dockerfile cho `api` + `worker`
- Multi-stage build để giảm size
- Health check trên app startup

```dockerfile
# Dockerfile.api
FROM python:3.12-slim as base
WORKDIR /app
COPY pyproject.toml pdm.lock .
RUN pip install pdm && pdm install

FROM python:3.12-slim as runtime
WORKDIR /app
COPY --from=base /app/.venv /app/.venv
COPY src/ migrations/ src migrations
ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000
HEALTHCHECK --interval=10s CMD python -c "import requests; requests.get('http://localhost:8000/health')"
CMD ["python", "-m", "uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

---

## Database Migration Discipline (Phase 07 H11)

**Expand/Contract Principle:**

Mọi migration PHẢI backward compatible với code một release trước (lúc code chạy version N-1, schema đã ở version N).

**Cụ thể:**
- **Add column:** Phải có DEFAULT hoặc nullable (`NULL`). Nếu `NOT NULL` bắt buộc, để nullable một release rồi mới `NOT NULL` ở release sau.
- **Drop column/table:** Không xóa ngay. Drop ở release N+1 sau khi code N không còn đọc nó.
- **Rename column:** Tạo cột mới → code đọc cả hai → drop cột cũ (3 bước qua 2 release).
- **Change type:** Nguy hiểm, thường cần cột intermediate.

**Downgrade:** Mọi migration phải có `downgrade()` (có thể `raise NotImplementedError("complex downgrade")`, nhưng phải có).

---

## Deployment Sequence (Phase 07 H11)

**Bắt buộc thứ tự** (script `scripts/deploy.sh`):

1. **Backup DB** → file `.dump.enc` mã hoá
2. **Stop worker + scheduler** (tránh cửa sổ old-code/new-schema ghi dữ liệu lệch)
3. **Alembic upgrade head** (chạy migration)
4. **Start api + worker + scheduler**
5. **Smoke test** → check health, admin, webhook, widget

**Rollback rule:**

- `git checkout <tag>` chỉ an toàn nếu tag đó có **schema COMPATIBLE** với DB hiện tại (backward compatible).
- Nếu migration không BC (breaking change), `git checkout` sẽ crash → **KHÔNG DÙNG**, khôi phục từ backup thay vì.

---

## Security Checklist

- [ ] Không hardcode credential (database, API key, tokens)
- [ ] Validation: input filter từ schema + service layer
- [ ] Auth: require `RequireAdmin` / `RequireEditor` dependency
- [ ] HMAC verify: constant-time compare
- [ ] Logging: không log sensitive data (PII, passwords, tokens)
- [ ] SQL injection: dùng SQLAlchemy param binding, không string concatenation
- [ ] CORS: whitelist origin từ config
- [ ] XSS: không dùng `innerHTML`, dùng `textContent` hoặc JSX
- [ ] Rate limit: fail-closed, từ config
- [ ] Error message: không lộ detail nội bộ (generic message cho client)
- [ ] Backup mã hoá: không accept plaintext dump
- [ ] Credential: không lộ qua `ps aux` hoặc log

---

## Shell Script Standards (Phase 07)

**Deploy scripts** (`scripts/*.sh`):

- `set -euo pipefail` ở đầu: fail fast, undefined var error, pipe fail
- Absolute path: `cd $(dirname "$0")` rồi dùng `pwd` → `SCRIPT_DIR`, `REPO_ROOT`
- Error handling: `trap` cleanup trước khi exit
- Credentials: không qua command-line arg (dùng env var / file), dùng `trap` xóa plaintext tạm
- Backup passphrase: đọc từ file (`BACKUP_ENCRYPTION_PASSPHRASE_FILE`), không từ biến env plain
- Output: lỗi → stderr, kết quả final → stdout (cho script cha capture)
- Comment: header explain quy tắc (ví dụ H11 thứ tự bắt buộc)

---

## Performance Checklist

- [ ] Database query: `EXPLAIN ANALYZE`, có index cho WHERE + JOIN
- [ ] N+1 queries: `joinedload()` hoặc batch query
- [ ] Asset size: admin < 200 KB gzip, widget < 10 KB gzip
- [ ] API response: < 100 ms (p99) cho admin, < 500 ms cho agent
- [ ] Async: IO-bound functions use `async`, không block event loop
- [ ] Caching: Redis cho config, TTL cho browser
- [ ] Batch: aggregate API calls (embedding, Haravan sync)

