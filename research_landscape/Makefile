PYTHON ?= python3
SCRIPTS := scripts

.PHONY: update discover review summarise build serve preview todo test compile

update:
	$(PYTHON) $(SCRIPTS)/update.py

discover:
	$(PYTHON) $(SCRIPTS)/discover.py

review:
	$(PYTHON) $(SCRIPTS)/review.py

summarise:
	$(PYTHON) $(SCRIPTS)/summarise.py

build:
	$(PYTHON) $(SCRIPTS)/build.py

serve: build
	$(PYTHON) $(SCRIPTS)/serve.py --host 0.0.0.0 --port 8000

preview: build
	$(PYTHON) $(SCRIPTS)/serve.py --host 127.0.0.1 --port 8000

todo:
	$(PYTHON) $(SCRIPTS)/todo.py render

test:
	$(PYTHON) -m unittest discover -s tests -v

compile:
	$(PYTHON) -m compileall -q $(SCRIPTS) tests
