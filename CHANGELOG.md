# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/),
and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- A screenshot of MyWhoosh paired with the bridge in the README.

### Fixed
- Retry instead of crashing when the stick doesn't answer at start-up (it can miss the first
  commands right after another program let go of it), and don't leave a hung process holding
  the stick.

## [0.1.0] - 2026-12-14

### Added
- ANT+ FE-C trainer and heart-rate strap served as a Wahoo Direct Connect device (FTMS, Cycling
  Power and Heart Rate services), advertised over mDNS.
- ERG (target power), simulation (grade and rolling resistance) and resistance-level control,
  with every command confirmed through the trainer's command-status page.
- Commands held while the trainer is silent, keepalive re-sends, and the last target re-applied
  after a reconnect.
- `--wait`: wait for the ANT+ stick and recover when it is unplugged.
- `--scan` to list ANT+ devices, `--radio-stats` for per-channel radio counters.
- Workarounds for openant on USB sticks: synchronous channels, low-priority heart-rate search,
  broadcast commands instead of acknowledged ones, and a clean stop on stick removal.
