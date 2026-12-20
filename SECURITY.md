# Reporting a security issue

I maintain the current `master` branch. Older commits and the historical `kiri-v1` tag receive no security updates.

Use [Report a vulnerability](https://github.com/Rena24Pt/ABEL/security/advisories/new) when private reporting is enabled. If unavailable, open an issue asking me to enable private reporting without disclosing any technical details. Include the commit, OS, affected component, expected behaviour and a minimal reproduction with dummy data in the private report. Never send live keys, private files, voice samples or complete logs.

## Before running ABEL

ABEL runs models that can act on this computer. Use an ordinary account. Start with a loopback model, no cloud credentials, default confirmations and a disposable project. Check the configured model endpoint and egress policy before sharing files. Treat model output, terminal text, web content and guest windows as untrusted. Keep configuration, audit logs, databases, agent homes and backups private. Older audit files can contain raw prompts and arguments. Rotate any credentials disclosed to unintended readers.

The host account, installed binaries, local source checkout and user services are trusted. Keep the checkout and service files outside projects you give agents. The core checks the avatar executable and binds side connections to its process. This cannot defend against an attacker who controls your account. The notice socket is accessible to processes with access to your runtime directory. Session state is advisory.

Use [protected launches](docs/agents-workspace-design.md) for interactive agents. They have outbound network access, can read project secrets and change shared files, and share a guest display. [Git isolation and upgrade instructions](docs/workflow/git-security.md) cover private agent metadata, read-only project Git directories, trusted global hooks and recovery. Stop older agents before upgrading. Do not mix mutually untrusted jobs. Review changes, hooks and configuration before using the repository on the host. A terminal emulator can interpret escape sequences. Disable clipboard queries and automatic actions in any external terminal used with these tools. Ordinary shells, existing jobs and direct CLI invocations are outside this isolation.

## CI

Each run resolves the Arch image once, writes its digest to the job summary and uses that digest for all three jobs. Packages still roll with Arch. Review the image, locked dependencies and pinned action revisions monthly and after security advisories. Pull requests run with read-only repository access and no project credentials.
