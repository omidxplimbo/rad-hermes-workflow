# RAD Hermes workflow v2.3.2

این پوشه منبع حقیقت workflow است. state machine همان چرخهٔ تأییدشده باقی مانده است:

`ANALYSIS + RAG → HUMAN_ANALYSIS_APPROVAL → DEV → TEST ↔ DEBUG → CRITIC → TECH_DOC → HUMAN_CODE_APPROVAL → FINALIZER → PRODUCT_DOCS → HUMAN_DOCS_REVIEW → HUMAN_MANUAL_TEST → PROJECT_DOCS → KNOWLEDGE → DONE`

## Hardening 2.3.2

- Machine-stage completion دیگر دو مرحله‌ای نیست. `rad_workflow_prepare_review` و `rad_workflow_advance` successor را idempotent می‌سازند و همان کارت machine را از داخل controller به `done` می‌برند. مدل بعد از `completed=true` باید stop کند؛ native `kanban_complete` برای RAD machine cards block است.
- تمام `HUMAN_*`ها همچنان native review card با `assignee=human` هستند و فقط Dashboard تصمیم آن‌ها را ثبت می‌کند.
- فقط Gateway `rad-orchestrator` dispatcher دارد؛ worker profileها dispatcher مستقل ندارند.
- Human-gate recovery فقط وقتی واقعاً repair لازم باشد event می‌نویسد و `review_reopened → ready` ناشی از تصمیم Dashboard را دوباره به review برنمی‌گرداند.
- Human decisionها summary مرحلهٔ تأییدشده را به handoff بعدی carry می‌کنند تا FINALIZER/PROJECT_DOCS/KNOWLEDGE مجبور به rediscovery نشوند.
- `PROJECT_DOCS` no-change fast path دارد و source/repository را دوباره بررسی نمی‌کند.
- `KNOWLEDGE` bounded dedupe/sync است؛ اگر reusable candidate جدیدی در handoff نیست فوراً `no_change` می‌دهد.
- `agent.max_turns` همهٔ profileها روی پیش‌فرض مستند Hermes یعنی `500` یکسان شده است؛ capهای شکنندهٔ 10/12/14 حذف شده‌اند و `tool_loop_guardrails.hard_stop_enabled=true` loopهای واقعی را متوقف می‌کند.
- تمام ۱۰ profile روی `stealth/ox-alpha` با provider native `openrouter` pin شده‌اند. مطابق مدل رسمی Hermes، تنظیمات غیرمحرمانه در `config.yaml` و credential در `.env` همان profile نگهداری می‌شود. این bundle به درخواست اپراتور credential را در `secrets/openrouter.env` حمل می‌کند و deploy آن را بدون حذف سایر secretها در `.env` هر profile merge می‌کند؛ فایل ZIP باید خصوصی نگه داشته شود.

## Runtime invariants

- native `kanban_complete` برای machine stages مسیر transition نیست؛ controller-owned completion تنها مسیر است.
- direct `kanban_create/link/request_review/request_changes/unblock` برای workerها block است.
- worker نمی‌تواند با terminal/process/file tools به Hermes control plane، `~/.hermes`، plugin یا Kanban DB دست بزند.
- Human gateها model-proof هستند و تصمیم `approve|reject` فقط از Dashboard route می‌شود.
- successor هر stage immutable و idempotent است؛ retry نمی‌تواند مسیر قبلی را عوض کند.
- handoff downstream فقط metadata stage خودش را دارد؛ envelope قدیمی `ANALYSIS` به requirement کپی نمی‌شود.

## Validate + deploy

```bash
chmod +x deploy.sh
./deploy.sh
```

Deploy قبل از install، validator و تمام regression testها را با Python خود Hermes اجرا می‌کند. سپس config/profile/pluginها را نصب، credential OpenRouter را در `.env` هر profile merge می‌کند، worker gatewayهای دائمی را stop، فقط orchestrator gateway را restart و live validation را اجرا می‌کند.

موفقیت فقط با این خط معتبر است:

`RAD_WORKFLOW_DEPLOY_OK controller=2.3.2`

به سورس Laravel پروژه Rad دست زده نمی‌شود.
