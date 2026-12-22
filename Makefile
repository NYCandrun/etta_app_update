# Etta CI gates. Run `make ci` to execute every gate that works on this host.
# macOS-only steps (full `cargo tauri build` producing a universal binary)
# are documented in the README and are NOT part of these Linux-runnable gates.

.PHONY: ci ci-fe ci-be typecheck lint test fixture fmt-check clippy cargo-test fe-build plugin-test plugin-test-fast

# Full CI: backend first (generates the contract fixture), then frontend.
ci: ci-be ci-fe

# ---- Frontend gates ----
ci-fe: typecheck lint test

typecheck:
	npm run typecheck

lint:
	npm run lint

test: fixture
	npm run test

fe-build:
	npm run build

# ---- Backend gates ----
ci-be: fmt-check clippy cargo-test

fmt-check:
	cd src-tauri && cargo fmt --check

clippy:
	cd src-tauri && cargo clippy --all-targets -- -D warnings

cargo-test:
	cd src-tauri && cargo test

# Generate the FE/BE contract fixture consumed by the TS round-trip test.
fixture:
	cd src-tauri && cargo test writes_contract_fixture

# ---- The Claude plugin (claude-plugin/) ----
# Separate from the desktop app's gates above: Python only, nothing to install.
# The same command runs on every push (.github/workflows/plugin.yml).
plugin-test:
	python3 -B claude-plugin/tools/check.py

# The quick files only; for use while working, not instead of plugin-test.
plugin-test-fast:
	python3 -B claude-plugin/tools/check.py --fast
