# Security

The bridge listens on a TCP port (36866 by default) on all interfaces, without authentication,
like a real Direct Connect trainer. Anyone on the same network can read your data and send
commands to your trainer. Run it on a home network you trust, and use `--port` or a firewall to
restrict it if needed.

To report a vulnerability, use GitHub's private vulnerability reporting on this repository
rather than a public issue.
