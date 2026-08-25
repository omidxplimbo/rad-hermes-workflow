# RAD workflow 2.3.1 — reliability hardening audit

## E2E baseline

Smoke واقعی تا `KNOWLEDGE → DONE` رسید، اما دو reliability defect داشت:

1. `PROJECT_DOCS` روی cap `12/12` timeout شد و retry دوم موفق شد.
2. `KNOWLEDGE` در run اول بدون terminal board completion خارج شد و `protocol_violation` خورد؛ retry دوم موفق شد.

Routing، Human Gateها و single-dispatcher topology در همان Smoke صحیح بودند.

## Root causes addressed

- **Fragile two-call machine termination:** مدل بعد از `rad_workflow_advance` باید جداگانه `kanban_complete` را به یاد می‌آورد. این dependency حذف شد؛ controller اکنون successor creation + current-card completion را idempotent commit می‌کند.
- **Artificial low turn caps:** capهای 10/12/14 باعث truncation taskهای قانونی شدند. تمام profileها اکنون `max_turns: 500` (پیش‌فرض مستند Hermes) دارند و loop safety با hard-stop guardrail باقی مانده است.
- **PROJECT_DOCS rediscovery:** no-change fast path اضافه شد؛ source/repository-wide search ممنوع است.
- **KNOWLEDGE wandering:** terminal stage به bounded dedupe/sync محدود شد؛ نبود candidate جدید فوراً `no_change` است.
- **Human repair event spam/race:** event فقط روی تغییر واقعی state نوشته می‌شود و ready شدن ناشی از Dashboard decision به review برگردانده نمی‌شود.
- **Context loss after human gates:** approved handoff summary به stage بعد carry می‌شود.
- **Model/provider pinning:** همه profileها روی `stealth/ox-alpha` با provider native `openrouter` pin شده‌اند. credential از `config.yaml` حذف شده و مطابق profile scoping خود Hermes در `.env` همان profile نصب می‌شود. deploy مقدار package را به‌صورت idempotent در `.env` هر profile merge می‌کند و سایر secretهای موجود را حفظ می‌کند.

## Safety invariants preserved

- Human stages فقط `human/review`.
- فقط orchestrator gateway dispatcher دارد.
- direct Kanban/control-plane bypassها block هستند.
- successor immutable/idempotent است.
- source Rad توسط controller/deploy تغییر نمی‌کند.

## Regression suite

`test_workflow.py` اکنون 40 سناریو دارد، از جمله full happy path + DEBUG loop، همه human approve/reject routeها، controller-owned completion، terminal KNOWLEDGE completion، single-dispatcher/human recovery، no-spam repair، Dashboard decision race، downstream envelope cleanup، fast paths، safe 500-turn Hermes budget، control-plane bypass و scoped RAG.

`deploy.sh` همین suite را دوباره روی runtime نصب‌شدهٔ Hermes اجرا می‌کند؛ package فقط وقتی قابل قبول است که test/validator/live validation همگی سبز شوند.
