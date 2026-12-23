# One gate, run the same way locally and in CI (.github/workflows/ci.yml). Tools: requirements-dev.txt.
SKILL := skills/decision-spec-plan
# each plugin folder ships alone; every per-plugin gate below runs once per folder
UPKEEP := skills/project-upkeep
SKILLS := $(SKILL) $(UPKEEP)
CODE := $(foreach s,$(SKILLS),$(s)/scripts $(s)/tests)
# coverage's SQLite data stays off Windows mounts, where it fails with disk I/O errors; one
# directory per checkout, so a parallel worktree's `coverage erase` cannot wipe this one's data
export COVERAGE_FILE ?= $(or $(TMPDIR),/tmp)/dsp-coverage$(subst /,-,$(CURDIR))/.coverage
# branch coverage measured 93.74% on 3c70cb6, 94.40% on b1678a6 (2026-11-11); only ever raised
COV_MIN := 94

.PHONY: check static fmt lint types arch deps dead workflows test cov installed

check: static cov installed

static: fmt lint types arch deps dead workflows

fmt:
	ruff format --check $(CODE)

lint:
	ruff check $(CODE)

types:
	basedpyright

arch:
	PYTHONPATH=$(SKILL)/scripts lint-imports

# the shipped scripts stay stdlib-only; tests are dev code, so their packages are dev pins
deps:
	for s in $(SKILLS); do deptry "$$s/scripts" || exit 1; done

dead:
	vulture $(CODE) --min-confidence 80

workflows:
	actionlint
	zizmor --persona=pedantic .github/workflows

test:
	python3 -m pytest

# the upkeep folder alone must reach the bar too, or the larger suite would carry it; with its
# suite left out of the run the last report shows the folder unrun and fails
cov:
	mkdir -p $(dir $(COVERAGE_FILE))
	coverage erase
	coverage run -m pytest
	coverage combine -q
	coverage report --fail-under=$(COV_MIN)
	coverage report --include='$(UPKEEP)/scripts/*' --fail-under=$(COV_MIN)

# the suite as an installed plugin runs it: no pyproject.toml, no repo around it; a fresh
# private temp dir, so no other user can plant a file the suite would run. Each plugin runs
# alone, so an import of the other plugin's modules fails here; then its docs tests run with
# both side by side in one skills/ folder, as a user who installs the pair has them
installed:
	for s in $(SKILLS); do (d=$$(mktemp -d) && trap 'rm -rf "$$d"' EXIT && cp -R "$$s" "$$d"/ && mkdir "$$d/skills" && cp -R $(SKILLS) "$$d/skills"/ && cd "$$d" && python3 -m pytest -q -p no:cacheprovider "$${s##*/}/tests" && python3 -m pytest -q -p no:cacheprovider "skills/$${s##*/}"/tests/test_*docs*.py) || exit 1; done
