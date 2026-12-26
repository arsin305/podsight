# Contributing to PodSight

Thank you for your interest in contributing to PodSight. Bug reports, packaging fixes, documentation improvements, and pull requests are all welcome.

By participating in this project, you agree to abide by the [Code of Conduct](CODE_OF_CONDUCT.md).

## Project scope and CCP EULA boundaries

PodSight is an unofficial community tool for EVE Online on Linux. It only displays window previews and switches window focus.

Contributions must stay strictly within CCP's EULA and Third Party Policy:

- No input broadcasting or multiplexing across clients
- No automation or macro execution
- No reading game memory or modifying game files

Pull requests or feature requests that cross these boundaries will not be accepted.

## Reporting bugs and requesting features

Before opening a new issue, please check [existing issues](https://github.com/arsin305/podsight/issues) and the Troubleshooting section of [README.md](README.md).

When filing a bug report, use the Bug Report form and include:

- PodSight version (`python3 podsight.py --version` or your installed package version)
- Linux distribution and desktop environment or compositor
- Session type (`echo $XDG_SESSION_TYPE`)
- EVE Online display mode (Fixed Window, Windowed, or Fullscreen)
- Relevant terminal output (`python3 podsight.py --debug` or `~/.local/state/podsight/podsight.log`)

For security vulnerabilities, please follow [SECURITY.md](SECURITY.md) instead of opening a public issue.

## Local development setup

PodSight is pure Python 3.8+ with zero pip dependencies. It relies only on system packages (`python3`, PyGObject, GTK 3, `libwnck` 3, plus optional `wmctrl`, `xdotool`, `gtk-layer-shell`, and `libayatana-appindicator`). See the Install section of [README.md](README.md) for per-distro package commands.

1. Fork and clone the repository:
   ```bash
   git clone https://github.com/<your-username>/podsight.git
   cd podsight
   ```
2. Run directly from the checkout:
   ```bash
   python3 podsight.py
   ```
3. Useful diagnostic flags:
   ```bash
   python3 podsight.py --version
   python3 podsight.py --help
   python3 podsight.py --debug               # per-frame capture diagnostics
   python3 podsight.py --stats               # FPS, capture latency, and RSS every 5 s
   PODSIGHT_IPC_DEBUG=1 python3 podsight.py  # trace layer-shell IPC messages
   ```

For an overview of the modules and architecture, see [CODE_WALKTHROUGH.md](CODE_WALKTHROUGH.md).

## Running checks and tests

Run the same offline verification commands that CI runs before opening a pull request:

```bash
python3 -m py_compile podsight.py podsight_pkg/*.py tests/*.py

bash -n install.sh uninstall.sh \
  packaging/podsight-launcher.sh \
  packaging/deb/build-deb.sh \
  packaging/rpm/build-rpm.sh \
  packaging/arch/PKGBUILD \
  packaging/appimage/AppRun \
  packaging/appimage/build-appimage.sh

appstreamcli validate --no-net assets/podsight.metainfo.xml

python3 -m unittest discover -s tests -v
```

Unit tests run headless using the Python standard library `unittest` module.

If your change affects live capture, overlay stacking, focus switching, window snapping, or memory behavior, also test manually against running EVE Online clients and note your distro, desktop environment, and session type (X11 or Wayland) in your pull request description.

## Style and documentation guidelines

- Keep Python code readable and idiomatic, with no external pip dependencies.
- Keep pull requests focused on one bug fix or feature at a time.
- Add or update unit tests in `tests/` for logic changes.
- Update [README.md](README.md) or [CODE_WALKTHROUGH.md](CODE_WALKTHROUGH.md) when changing user-facing settings, CLI flags, or architecture.
- Avoid em-dashes in documentation and user-facing text (use commas, colons, hyphens, or separate sentences).

## Opening a pull request

1. Create a branch from `main` for your change.
2. Make your changes and run the offline checks above.
3. Open a pull request against `main` and fill out the pull request template.
