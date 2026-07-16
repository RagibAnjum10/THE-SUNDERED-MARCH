.PHONY: dev test evals lint build up down

up:            ## run the full stack
	docker compose up --build

down:
	docker compose down

dev-backend:   ## run backend locally (needs .env)
	cd backend && uvicorn app.main:app --reload --port 8000

dev-frontend:
	cd frontend && npm run dev

test:
	cd backend && LLM_PROVIDER=mock EMBEDDING_PROVIDER=local pytest -q

evals:
	cd backend && LLM_PROVIDER=mock EMBEDDING_PROVIDER=local python -m evals.run_evals --suite deterministic

lint:
	cd backend && ruff check .

build:
	docker build ./backend && docker build ./frontend
