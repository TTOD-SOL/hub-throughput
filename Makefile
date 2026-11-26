# `make all` rebuilds everything from the seed. Override replications with: make all REPS=30
REPS ?= 300
RUN = uv run python -m
DBT = uv run dbt
DBT_FLAGS = --project-dir dbt --profiles-dir dbt

.PHONY: all data warehouse sql stats check sim roi tableau report test lint

all: data warehouse sql stats check sim roi tableau report

data:
	mkdir -p warehouse
	$(RUN) generator.generate

warehouse:
	$(DBT) build $(DBT_FLAGS)

sql:
	$(RUN) analysis.run_sql

stats:
	$(RUN) analysis.stats

check:
	$(RUN) tests.realized

sim:
	$(RUN) sim.sortline --reps $(REPS)

roi:
	$(RUN) analysis.roi

tableau:
	$(RUN) tableau.export

report:
	$(RUN) report.build

test:
	uv run pytest

lint:
	uv run ruff check .
	uv run ruff format --check .
