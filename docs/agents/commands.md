# Every command

Notes for coding agents, moved out of `CLAUDE.md`. The rules there come first.

```
uv sync                                   # install
uv run pytest                             # tests, the Playwright browser test included
BUILDMETRIC_TEST_STORE=memory uv run pytest   # the same, the app on memory object stores
uv run ruff check . && uv run ruff format --check .
find src/buildmetric/app/static -name "*.js" -print0 | xargs -0 -n 1 node --check   # as modules
uv run python -m buildmetric.licences --check   # third-party licences up to date (also with
                                                # --extra hosted; --write needs the extra)
uv run buildmetric takeoff examples/sample_hostel.yaml -o out/sample.xlsx --json out/sample.json
uv run buildmetric check examples/sample_hostel.yaml
uv run buildmetric takeoff examples/sample_frame.yaml -o out/frame.xlsx   # footings (synthetic)
uv run buildmetric estimate examples/sample_estimate.yaml -o out/estimate.xlsx   # three blocks
uv run buildmetric estimate examples/sample_estimate_priced.yaml -o out/priced.xlsx  # priced
uv run buildmetric extract plan.pdf --draft out/draft.yaml --level GF   # PDF or DXF
uv run buildmetric extract fdn.pdf --structural --draft out/fdn.yaml --level FDN
uv run buildmetric extract plan.pdf --scale 1:100                        # scale given by hand
uv run buildmetric compare out/sample.json reference.xlsx --sheet NAME   # benchmark
uv run buildmetric compare gf.yaml reference.xlsx --sheet NAME --floor GF  # one floor
uv run buildmetric compare gf.yaml reference.xlsx --sheet NAME --floor GF --report out/gf.md
uv run pytest tests/test_e2e.py           # browser test only; Edge/Chrome if no Playwright Chromium
uv run buildmetric serve --data data       # local web app, http://localhost:8765
uv run buildmetric user add NAME --role owner --data data   # an account (asks the password)
uv run buildmetric serve --auth --data data                  # sign-in required
uv sync --extra hosted                                       # the hosted stores' libraries
docker compose -f deploy/hosted-test/compose.yaml up -d --wait   # PostgreSQL + S3, synthetic
BUILDMETRIC_TEST_STORE=hosted uv run --extra hosted pytest       # the tests on them
uv run --extra hosted buildmetric storage init|check|migrate|export   # deploy/hosted-test/README.md
uv run buildmetric storage backup -o backup.zip [--data data] [--store local|hosted]
uv run buildmetric storage restore backup.zip [--data data] [--store local|hosted] [--resume]
uv run buildmetric storage upgrade-schemas [--data data] [--store local|hosted] [--dry-run]
uv run buildmetric doctor [--data data] [--store local|hosted] [--json]
```
