PY ?= python3

.PHONY: install lint format typecheck test check run agent appimage service clean

install:            ## install DriveSync and the dev tools (editable)
	$(PY) -m pip install -e ".[dev]"

lint:               ## ruff lint + format check
	ruff check src tests
	ruff format --check src tests

format:             ## auto-format
	ruff format src tests
	ruff check --fix src tests

typecheck:          ## mypy (strict)
	mypy

test:               ## unit + integration tests (needs rclone on PATH or DRIVESYNC_RCLONE)
	QT_QPA_PLATFORM=$${QT_QPA_PLATFORM:-offscreen} $(PY) -m pytest -q

check: lint typecheck test

run:                ## open the app window
	$(PY) -m drivesync

agent:              ## run the agent in the foreground with debug logs
	$(PY) -m drivesync agent --verbose

service:            ## install + start the agent as a systemd user service
	$(PY) -m drivesync install-service

appimage:           ## build dist/DriveSync-<version>-x86_64.AppImage
	./scripts/build_appimage.sh

clean:
	rm -rf build dist packaging/appimage/AppDir .pytest_cache .mypy_cache .ruff_cache
