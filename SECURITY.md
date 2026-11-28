# Security

NEXUS AI processes private workspace data and may later allow authorized provider calls and tools. The [system requirements](docs/requirements/system.md) define required controls. The [security architecture](docs/architecture/security-and-isolation.md) explains how the application will enforce them.

The current single-user app listens on the loopback interface and has no sign-in. Run it on a trusted personal computer. Authentication and user-level authorization are required for shared or hosted use.

Use synthetic, licensed, or approved data for development and evaluation. Keep credentials and private content out of issues, logs, fixtures, and benchmark artifacts. Real workspace content may cross a provider boundary only under an approved outbound-data policy.

Report a suspected security issue privately to the project maintainer. Include the affected capability, expected behavior, observed impact, and sanitized evidence. The maintainer should record the disposition and coordinate any disclosure. A dedicated reporting channel can be established before external release.
