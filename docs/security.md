# Security and known limits

## What is protected, and how

| Risk | Protection |
|---|---|
| Other devices reaching Winchester | It listens only on `127.0.0.1`. The address cannot be configured. |
| A website you visit calling the API | Host, Origin and a custom header are checked on every request, which stops DNS rebinding and cross-site requests. |
| A web page giving agents instructions | Outside text is marked as untrusted. Once an agent has read any, every change it proposes needs approval, even a preauthorized one. |
| An agent leaking data through a link | Agents can open only links that came from search or from you. Private network addresses are blocked. |
| Acting without permission | External actions need approval by default. An approval covers one exact action, once. Purchases, trading and similar actions are unsupported. |
| Private memory reaching the cloud | Cloud models are off by default. Sensitive memories never go to a cloud model or to an agent that can use the network. |
| A connector changing its tools | New tools start switched off. A tool whose definition changes switches off until you review it. |
| Keys leaking | Keys are kept in the macOS Keychain and removed from logs and results. |

## What is not protected

- **Other software on your Mac.** Any program running as you can reach the local API and read `~/.winchester`. There is no password. Use FileVault to protect a lost Mac.
- **MCP servers you add.** They run with your full user account, outside Winchester's control. Add only software you trust.
- **Search terms.** With web access on, search words and the addresses of opened pages leave the Mac.
- **Backups.** They are not encrypted.
- **Being wrong.** A source next to a statement means the agent cited it. Only "matching quote" means the words were found on the page. The second look uses the same small model unless you choose another.

## Not built or not tested

- Meaning-based (embedding) memory search is not built.
- The OpenClaw, Brave, SearXNG and Claude connections are tested against stand-ins, not the real services.
- Sending email, posting to social media and reading calendars need a connector. None is included.

## Reporting a problem

Open a private security advisory on the GitHub repository. Do not include keys or personal data.
