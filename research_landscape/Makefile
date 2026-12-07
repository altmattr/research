PYTHON ?= python3
SCRIPTS := scripts

.PHONY: update discover status build serve preview todo test compile

# Unattended: discover (OpenAlex search only), then build. flock stops two
# runs overlapping (e.g. the systemd timer and a manual run).
update:
	@mkdir -p state
	flock -n state/update.lock sh -c '$(PYTHON) $(SCRIPTS)/discover.py; status=$$?; $(PYTHON) $(SCRIPTS)/build.py && exit $$status'

discover:
	$(PYTHON) $(SCRIPTS)/discover.py

status:
	$(PYTHON) $(SCRIPTS)/review.py status

build:
	$(PYTHON) $(SCRIPTS)/build.py

serve: build
	$(PYTHON) -m http.server --bind 0.0.0.0 --directory site 8000

preview: build
	$(PYTHON) -m http.server --bind 127.0.0.1 --directory site 8000

todo:
	$(PYTHON) $(SCRIPTS)/todo.py

test:
	$(PYTHON) -m unittest discover -s tests -v

compile:
	$(PYTHON) -m compileall -q $(SCRIPTS) tests
