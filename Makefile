.PHONY: test lint demo

lint:
	ruff check .

test:
	pytest -q

demo:
	awr2azure size tests/fixtures/awr_sample.txt --db-size-gib 1800 --ha --out out
