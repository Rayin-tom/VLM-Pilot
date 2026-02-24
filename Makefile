.PHONY: lint test run clean

lint:
	ruff check .

format:
	ruff format .

test:
	pytest tests/ -v

run:
	python main.py

clean:
	find . -type d -name __pycache__ -exec rm -rf {} +
	find . -type f -name "*.pyc" -delete
