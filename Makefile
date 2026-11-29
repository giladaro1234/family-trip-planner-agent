.PHONY: install dev-install lint test eval adk-web web run tf-init tf-validate tf-plan verify-offline

install:
	pip install -e .

dev-install:
	pip install -e ".[dev]"

lint:
	ruff check family_trip_planner tests scripts

test:
	pytest

eval:
	pytest tests/test_golden_eval_suite.py
	@echo "To run live ADK LLM evaluation with a Gemini API key:"
	@echo "  adk eval family_trip_planner evals/family_trip_golden.evalset.json --config_file_path=evals/eval_config.json"

adk-web:
	adk web --port 8000 .

web:
	python -m family_trip_planner.web.server

run:
	python -m family_trip_planner.runner

verify-offline:
	python3 scripts/verify_offline.py

tf-init:
	cd infra/terraform && terraform init -backend=false

tf-validate:
	cd infra/terraform && terraform fmt -check -recursive && terraform validate

tf-plan:
	cd infra/terraform && terraform plan
