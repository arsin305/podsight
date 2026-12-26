# Security Policy

## Supported Versions

Security fixes are applied to the latest minor release on the `main` branch. Older versions are not backported.

| Version | Supported |
| --- | --- |
| 0.10.x (latest) | Yes |
| < 0.10.0 | No |

## Reporting a Vulnerability

Please do not report security vulnerabilities through public GitHub issues.

Use GitHub Private Vulnerability Reporting to submit a report confidentially:

- [Report a vulnerability privately](https://github.com/arsin305/podsight/security/advisories/new)

Please include as much of the following as you can:

- A description of the vulnerability and its potential impact
- Steps to reproduce or a proof of concept
- Affected PodSight version, installation method (`.deb`, `.rpm`, AppImage, `install.sh`, or source), and Linux environment (distro, desktop environment, X11 or Wayland)
- Any suggested mitigation or fix, if you have one

## What to Expect

PodSight is maintained as an open-source hobby project. Reports are reviewed on a best-effort basis, with a goal of acknowledging new reports within 7 days. Once confirmed, we will work on a fix and coordinate disclosure through the GitHub security advisory.

## Scope Notes

PodSight runs locally on the user's desktop, makes no network requests, collects no telemetry, and does not access EVE Online credentials or game memory. Examples of security-relevant issues in scope include:

- Command or script injection (for example, via window titles, config values, subprocess calls, or KWin D-Bus scripts)
- Unsafe file permissions, path traversal, or symlink handling in config/state paths, installers, or packaging scripts
- Unsafe IPC parsing or privilege boundary issues in the Wayland layer-shell helper daemon
