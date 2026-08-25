# RAD workflow 2.3.2 — final smoke checklist

- [ ] `./deploy.sh` با `RAD_WORKFLOW_DEPLOY_OK controller=2.3.2` تمام شود.
- [ ] regression suite عدد `Ran 40 tests` و `OK` بدهد.
- [ ] فقط Gateway `rad-orchestrator` dispatcher فعال داشته باشد.
- [ ] هر ۱۰ profile با `stealth/ox-alpha` و provider=`openrouter` بالا بیایند و `.env` همان profile دارای `OPENROUTER_API_KEY` و `OPENROUTER_BASE_URL=https://openrouter.ai/api/v1` باشد.
- [ ] ANALYSIS با یک `rad_workflow_prepare_review` هم `HUMAN_ANALYSIS_APPROVAL` بسازد و هم خودش `done` شود.
- [ ] هیچ machine agent بعد از controller tool نیاز به `kanban_complete` نداشته باشد.
- [ ] DEV → TEST؛ TEST fail → DEBUG → TEST؛ TEST pass → CRITIC.
- [ ] CRITIC fail → DEV؛ pass → TECH_DOC.
- [ ] TECH_DOC → HUMAN_CODE_APPROVAL.
- [ ] Human code approve → FINALIZER → PRODUCT_DOCS.
- [ ] PRODUCT_DOCS → HUMAN_DOCS_REVIEW.
- [ ] Human docs approve → HUMAN_MANUAL_TEST.
- [ ] Manual approve → PROJECT_DOCS → KNOWLEDGE → DONE؛ reject → DEV.
- [ ] هیچ `HUMAN_*` با profile مدل spawn نشود.
- [ ] `radwf_human_gate_repaired` روی gate سالم spam نشود.
- [ ] کارت downstream metadata stage خودش را داشته باشد و `stage_id: ANALYSIS` stale در requirement نداشته باشد.
- [ ] PROJECT_DOCS/KNOWLEDGE بدون برخورد به capهای قدیمی 10/12/14 و بدون protocol_violation تمام شوند.
- [ ] eventهای جدید `controller_version: 2.3.2` و machine completion event `radwf_controller_completed` داشته باشند.
