# Mac apps (experimental)

Axon OS can try to start Intel macOS programs through [Darling](https://darlinghq.org), an open-source runtime.
This is an experiment. It is off by default, it is not in the ISO, and it does not make Mac games work.

## What to expect

- Command-line programs have the best chance. Darling's own documentation calls support for apps with windows
  experimental. Look an app up in Darling's [AppDB](https://appdb.darlinghq.org) first.
- Intel (x86_64) programs only. The launcher refuses programs built only for Apple Silicon.
- Apps from the Mac App Store have to be downloaded on a real Mac first. iOS apps are out of scope.
- Double-clicking a Mac app does nothing special. You start it yourself.

## Setting it up

1. In Game Center > Compatibility, install **Mac app launcher (experimental)**. It contains only `axon-darling-run`.
2. Install Darling itself, following [its instructions](https://docs.darlinghq.org/build-instructions.html). Darling
   recommends its nightly builds, which are made for Ubuntu 26.04. They are untested snapshots, and there is no version
   Axon could pin and check, so Axon does not download them for you.
3. Start an app:

   ```bash
   axon-darling-run ~/Downloads/SomeApp.app
   ```

The launcher reads `Contents/Info.plist` to find the program in the bundle, checks what processor it was built for, and
runs `darling exec` with it.

## Limits

- Darling runs in a container, but your Linux home folder is visible inside it. Only start programs you trust.
- On Ubuntu 24.04 some libraries Darling expects are older or missing.

## Status

| What | State |
|---|---|
| Launcher: bundle lookup, processor check, messages | Tested with small stand-in files (`tests/test_darling_run.py`) |
| Launcher with a real Darling and a real Mac app | Not tested yet |
| Playability badges for Mac games | Not planned |

Darling facts checked in its documentation on 2026-12-31.
