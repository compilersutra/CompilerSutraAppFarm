# AppFarm Coverage & Compatibility Audit

## Summary
- Total apps: 116
- Recipes: 154
- Heuristic functional-ish: 104
- Heuristic version-only: 50
- Tier-1 apps: 14 (all declared functional)

## Findings (prioritized)
1. Many recipes use version-only tests (50) -> false-green risk. Location: apps/*/versions/*/recipe.json test.command. Priority P0.
2. Platform-specific recipes: openssl linux-x86_64, lua make linux. Location: those recipes. Priority P0.
3. Static /tmp paths remain in some recipes beyond four fixed. Priority P1.
4. Missing checksum pinning in source metadata. Priority P1.
5. GCC/Clang provenance not uniformly recorded. Priority P1.
6. Repeated run report consistency depends on --continue. Priority P1.
7. Missing JUnit now addressed but not validated in Jenkins. Priority P2.

## Recommendation
Address recipe test quality before upstream LLVM CI certification.
