# Security note

**What is protected:** customer records in each country, and the ability to send SMS messages.

**Who is not trusted:** anyone without a token, agents who try to go beyond their country or
permissions, and the text inside records. Claude's own choices are not trusted either: every rule is
enforced in the gateway, not in a prompt.

| Threat | Defence |
| --- | --- |
| A stolen token from another system | The token must name this gateway as its audience |
| A forged or altered token | RS256 signature check with a fixed algorithm, plus issuer and expiry checks |
| An agent asks for another country's customer | The country comes from the token, and no tool accepts one |
| A read-only agent sends messages | `resend_message` needs `support:write` and is hidden without it |
| Instructions hidden in SMS text | SMS text is dropped before Claude sees it |
| A crafted ID that points to another path | IDs must match a strict pattern, and are escaped in the URL |
| A retry sends the SMS twice | One fixed idempotency key for each message |
| An agent denies making a request | An audit line records the user, tool, arguments and result |
| Customer numbers leak through logs | The audit log and the server log keep only the first three and last three digits |
| A web page drives a local gateway | Unknown `Host` and `Origin` headers are refused |

## Known gaps

- **An error traceback in the server log is not masked.** Only log messages are.
- **Token signing keys do not rotate.** The gateway reads one public key from a file. A real identity
  provider publishes its keys at a URL, and the gateway has to follow them.
- **A stolen token works until it expires.** Keep lifetimes short.
- **There is no rate limit.** An agent could look up many customers in their own country.
- **Someone with access to the server can edit the audit log.** In production, send it to a store that does
  not allow changes.
- **Rejected tokens appear only in the web server's log**, not in the audit log.
- **Traffic is plain HTTP on one machine.** In production, put TLS in front.
- **`dev-token` and `local-stack` are for local use only.** Anyone with the local private key can create a
  token.
