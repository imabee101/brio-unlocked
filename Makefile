PYTHON ?= python3

.PHONY: test test-tools test-engine test-picture format
test: test-tools test-engine test-picture

test-tools:            ## firmware tool against a simulated camera (safety net: pip install keystone-engine unicorn)
	$(PYTHON) -m unittest discover tests

test-engine:
	cd engine && cargo fmt --check && cargo clippy --release --all-targets --locked -- -D warnings && cargo test --release --locked

test-picture:          ## picture quality on a synthetic scene (pip install numpy pillow)
	cd engine && cargo build --release --locked
	$(PYTHON) tools/simulate.py check

format:
	cd engine && cargo fmt
	clang-format -i engine/shaders/*.comp engine/shaders/*.glsl
