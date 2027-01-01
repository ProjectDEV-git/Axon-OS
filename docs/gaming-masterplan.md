# Axon OS gaming masterplan

Status document for Windows/Mac game support, performance claims, and Pro.
Phases 1–6 of the original ISO gaming work are described in [gaming.md](gaming.md).
This file owns the **compatibility product**, **benchmark gate**, **Mac experimental**
track, and **business** outline.

## Product claim (allowed)

> Best-in-class **supported** Windows PC games on Axon (Steam / Proton / APEX-WIN),
> with honest playability status for everything else. Experimental Mac `.app` support
> is opt-in and never promised as complete.

Forbidden marketing: “all games”, “beats anti-cheat”, “most optimized OS ever” without
numbers from [benchmarks/](benchmarks/).

## Support tiers

| Tier | Badge | Meaning |
|------|--------|---------|
| `verified` | Verified | Native Linux version on Steam, or rated platinum on ProtonDB. Not tested by Axon itself |
| `playable` | Playable | Rated gold or silver on ProtonDB; Game Center **Fix** installs Proton-GE |
| `untested` | Untested | No curated entry yet; try ProtonDB / Are We Anti-Cheat Yet links |
| `wont_run` | Won't run | Known blocker (almost always **kernel anti-cheat**). No bypass work. Ever. |

Curated data: `data/gaming/playability.json`, shipped with `axon-gaming-catalog`.
Lookups: `services/axon-gaming/playability.py` and D-Bus `org.axonos.Gaming.LookupPlayability`.

### Kernel anti-cheat

Titles that need a Windows kernel driver (Riot Vanguard, some Easy Anti-Cheat /
BattlEye builds) are `wont_run`. Axon shows why and links to Are We Anti-Cheat Yet.
There is **no** plan to cheat, hook, or reimplement Windows kernel anti-cheat.

## Benchmark gate

Nothing becomes a **default** performance tweak (GPU GameMode opts, sched_ext,
alternate Mesa) until:

1. The five-game method in [benchmarks/README.md](benchmarks/README.md) has been run
2. Results exist for **AMD and NVIDIA** under `docs/benchmarks/results-*.md`
3. Axon median FPS is ≥ stock Ubuntu on that set

Until then, GPU GameMode options stay **opt-in** and labeled experimental.
See [benchmarks/GATE.md](benchmarks/GATE.md).

## Mac `.app` (experimental)

- Runtime: Darling-class translation, **download-later** via Game Center (`darling` catalog item)
- Wrapper: `axon-darling-run` — refuses Apple Silicon-only binaries with a clear message
- Docs: [mac-apps-experimental.md](mac-apps-experimental.md)
- v1 success: installable runtime + documented spike, **not** “Mac games work”

Out of scope for v1: App Store DRM, iOS apps, shipping Darling in the ISO, default
double-click for all Mac software.

## Windows path (ship)

1. Steam + Vulkan + GameMode in the ISO (`axon-gaming-core`)
2. Proton-GE via ProtonPlus (Starter Pack / welcome default when online)
3. APEX-WIN (`axon-apex-run`) for loose `.exe` / `.msi`, Tier 0 + GameMode
4. Playability badges + Fix in Game Center; Intent Bar “will X run?”
5. `kernel/axon-winabi` stays off the critical path until it builds and passes tests

## Business (Axon Pro)

| Offer | Customer pays for |
|-------|-------------------|
| **Axon Pro** | Priority game-setup help, curated playability sync, known-good Proton presets |
| **Hardware partners** | Preinstall / “Axon Ready” PCs |
| **Optional cloud AI** | Later: Axon-routed paid models (today keys go to third parties) |

The MIT desktop stays free. Game Center shows nothing about Pro until sign-ups have somewhere
to go; billing (Stripe) comes after the playability service exists. Do not paywall Steam,
Proton, or core AI.

## Phase checklist

- [x] Phase 0 — this document + tier definitions
- [x] Phase 1 — playability service, badges, Fix, AC dialog, Proton-GE welcome default
- [ ] Phase 2 — publish benches; gate tweaks; 26.04 Gamescope/ntsync verification notes
- [x] Phase 3 — Darling experimental catalog + wrapper + spike doc
- [x] Phase 4 — welcome / tokens / Intent Bar playability phrases
- [ ] Phase 5 — Pro sign-up surface (needs a real endpoint first; the local-only stub was removed)

## Explicit non-goals

- Bypassing or reimplementing Windows kernel anti-cheat
- Claiming full Mac or Windows coverage
- Shipping WinABI or Darling in the ISO
- Unmeasured “fastest OS” claims
