# Benchmark gate

No performance change becomes a default in Axon OS, and no performance claim is published, before it passes this gate.
How to measure is in [README.md](README.md).

## What has to pass

This covers GPU tweaks in GameMode, `sched_ext` schedulers, other kernels and other Mesa builds.

1. The five-game method was run three times per game and configuration.
2. There is one results file for an AMD card and one for an NVIDIA card: `results-amd-<date>.md` and
   `results-nvidia-<date>.md`, each naming the processor, graphics card, driver, kernel and date.
3. No game is more than 5% slower than stock Ubuntu on either machine, in average or 1% low.
4. At least one game is clearly faster (more than 5%) in both average and 1% low.
5. The change can be turned off in Game Center, and turning it off was tried.

If any point fails, the change stays optional and is labelled experimental.

## Status

| Change | AMD results | NVIDIA results | Default? |
|---|---|---|---|
| GPU tweaks in GameMode | none | none | No, opt-in |
| Gaming kernel (Ubuntu HWE) | none | none | No, opt-in |
| `sched_ext` scheduler | none | none | No, not shipped |
| Newer Mesa | none | none | No, not shipped |

No numbers have been recorded yet, so Axon OS makes no speed claims.

## What may be said

- Allowed: what a feature does, such as "pauses AI while you play".
- Not allowed without a results file here: any percentage, "faster", or "most optimized".
