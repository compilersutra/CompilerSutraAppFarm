# AppFarm Reliability Certification

## Tests executed
- Command: `pytest -q -m "not integration"`
- Result: 55 passed, 3 deselected, 0 failed
- `csfarm validate-recipe --tier1`: 14 ok

## Changes verified
- libpng false-green fallback removed
- static /tmp paths made PID-unique
- batch_run stale report loading gated on --continue
- JUnit XML generation added
- failure_kind classification added to pipeline results

## Git commit SHA
ab5bfef41148cc7376d1702054581c7372b6a218

## Limitations
- Concurrent execution not fully exercised locally
- Jenkins/Groovy validation pending
- Checksum verification not yet implemented
