# Handy shortcuts. Run `make help` to list them.
.PHONY: help up down logs test evals smoke review backend frontend

help:
	@grep -E '^[a-z]+:.*##' Makefile | sed 's/:.*##/  -/'

up: ## start the full stack in Docker (dashboard on http://localhost:5173)
	docker compose up --build -d

down: ## stop the stack (add ARGS=-v to wipe the database)
	docker compose down $(ARGS)

logs: ## follow backend logs
	docker compose logs -f api ingestor agent

test: ## run backend unit tests
	cd backend && pytest -q

evals: ## replay the 50 eval scenarios against the agent
	cd backend && python -m evals.run_evals

smoke: ## end-to-end check against a running backend (URL=http://localhost:8000)
	python scripts/smoke_test.py $(or $(URL),http://localhost:8000)

review: ## run the AI review guardrail on your branch (needs GROQ_API_KEY or similar)
	python scripts/ai_review.py --base origin/main

backend: ## run the backend without Docker (in-memory, zero setup)
	cd backend && uvicorn app.main:app --reload --port 8000

frontend: ## run the dashboard dev server
	cd frontend && npm install && npm run dev
