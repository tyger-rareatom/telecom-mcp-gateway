# Design decisions

Each section states a decision, the reason and its cost.

## The country comes from the token, never from a tool argument

**Decision.** Each token names one country. The gateway reads it in one function,
`current_country_code()`, and picks that country's platform. No tool has a `country` argument.

**Reason.** A country argument would be filled in by Claude, and Claude can be mistaken or misled by
text in a record. With no argument there is nothing to get wrong.

**Cost.** Someone who works across countries needs one token for each.

## Each country has its own platform key

**Decision.** The gateway holds a separate API key for each platform.

**Reason.** It is a second barrier. If a bug sent a Northland request to Eastland with the
Northland key, Eastland would refuse it.

**Cost.** More keys to store and rotate.

## Six tools for support tasks, not one for each endpoint

**Decision.** Each tool answers a question that a support agent asks. `list_recent_activity` turns a
phone number into record IDs, and records link to each other by ID.

**Reason.** Customers know their phone number, not a message ID. A short list of distinct tools also
makes it easier for Claude to pick the right one.

**Cost.** A new kind of question may need a new tool.

## Tools return an allow-list of fields

**Decision.** The models in `models.py` name every field that Claude can see. The platform also sends
customer names and SMS text; both are dropped.

**Reason.** SMS text can hold one-time passwords. It can also hold instructions written to mislead
Claude. If a platform adds a field tomorrow, it stays hidden until someone adds it here.

**Cost.** Claude can say that a message failed, but not what it said.

## The resend key comes from the message ID

**Decision.** `resend_message` sends the key `resend:<message ID>`. The platform sends one SMS for each
key, however many requests arrive.

**Reason.** The usual design lets the caller supply a random key. Here the caller is a model, and it
could choose a new key when it retries. A key made from the message cannot change, and it is the same on
every gateway instance, so the instances need no shared store.

**Cost.** Each message can be resent once. If the new one fails too, it has its own ID and can be resent
by that ID.

## The audit log is written before the tool runs

**Decision.** Each call writes a `started` line, then a line with the outcome. If the first line cannot be
written, the call is refused. The outcome of a resend includes the new message ID and `already_resent`,
so the log tells a repeat from a new SMS. No other result data is kept.

**Reason.** Writing only at the end would lose the record of a call that crashed halfway.

**Limit.** The gateway tries each request twice, and the platform can send the SMS while its answer is
lost:

- One lost answer: the call shows `already_resent: true`, because the second try finds the SMS already sent.
- Both answers lost: the call shows `error`, although the SMS was sent. The next call shows
  `already_resent: true`.

So an `error` on a resend means "unknown" when the reason is that the platform is not responding. Check
the customer's recent activity to see whether the SMS was sent.

**Cost.** Two lines for each call, and the gateway stops working if its log disk is full. For access to
customer data, that is the safer failure.

## Permission and audit checks sit in one middleware

**Decision.** `ToolPolicy` wraps every call. A tool that is not on the `READ_TOOLS` list needs the write
permission.

**Reason.** A new tool gets both checks automatically. If its author forgets the list, the tool is too
strict, not too open.

**Cost.** The SDK marks its middleware interface as provisional, so an SDK upgrade may need a change here.

## No sessions

**Decision.** The gateway keeps nothing in memory between requests.

**Reason.** Any instance can answer any request, so adding instances is simple. The 2026-07-28 version of
MCP removed sessions from HTTP for the same reason. `stateless_http=True` gives older clients the same
behaviour.

**Cost.** Anything that must be remembered has to live in a platform.

## An outage is never reported as "not found"

**Decision.** A missing record and a platform that does not answer give Claude different messages.

**Reason.** Otherwise Claude could tell a customer that a payment does not exist when the system was
only down.

**Cost.** None of note.

## The simulator is in Python for now

**Decision.** The first version has a Python simulator, reached only over HTTP.

**Reason.** One language and one install command keep the first version quick to run. Because the gateway
knows only the HTTP interface, a Java and Spring Boot service can replace the simulator later.

**Cost.** This version does not yet show the gateway working with a Java service.
