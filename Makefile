.PHONY: up down break fix deploy test logs n8n-import

up:
	APP_VERSION=$$(cat data/current_version 2>/dev/null || echo 1.0) docker compose up -d --build
	@$(MAKE) --no-print-directory n8n-import
	@echo "demo-api http://localhost:8000  prometheus http://localhost:9090  n8n http://localhost:5678  agent http://localhost:8080"

down:
	docker compose down

break:
	curl -s -X POST http://localhost:8000/break; echo

fix:
	curl -s -X POST http://localhost:8000/fix; echo

deploy:
	@test -n "$(v)" || (echo "usage: make deploy v=1.1" && exit 1)
	./scripts/deploy.sh $(v)

test:
	cd agent && uv run --python 3.12 --with-requirements requirements.txt --with-requirements requirements-dev.txt pytest -q

logs:
	docker compose logs -f agent n8n

n8n-import:
	./scripts/n8n-import.sh
