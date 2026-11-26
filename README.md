# decision

Service quyết định của Smart Contract Workflow: chấm một mốc theo một phiên bản bộ luật, ra quyết định,
số tiền và vết luật. Python (FastAPI). Thẻ service: `service/SERVICE.md`; hướng dẫn: `CLAUDE.md`.

```bash
pip install -e ".[dev]" && pytest -q
uvicorn app.main:app --reload --port 3006
```
