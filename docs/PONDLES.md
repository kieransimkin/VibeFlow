# Pondles (VibeFlow 0.3.0)

A Pondle is one completed reasoning-model result. It is not a CUE, a request,
loading/progress message, error, model-internal chain-of-thought or permission
for an agent to act. The first kind is `reasoning.result`. Further Potbot event
families should get separately specified contracts, rather than overloading it.

The producer calls `ensure_service(producer="Potbot")`. The same-account registry
advertises `Potbot-<PID>` (Unix socket or Windows named pipe) and `pondles` in
`capabilities`. Subscribe/unsubscribe using the existing token-authenticated
Socket.IO contract. `pondles` has one JSON argument and an ACK `{"ok": true}`
after archive commit. Older trays can still subscribe to the other groups.

Required content: `producer: "Potbot"`, `kind: "reasoning.result"`, `result_id`
(32 lowercase hexadecimal UUID), `provider`, `model`, `role`, `source` (`hosted`,
`interactive`, `native_checked`), `completed_ns` (Unix nanoseconds), `text`
(string up to 32 KiB UTF-8 or null), `truncated` (boolean), `usage` (null or a
nonempty object of reported nonnegative `input_tokens`, `output_tokens`,
`total_tokens`, `reasoning_tokens`). The transport adds `schema: 1`, `pid`,
`instance_id`, `sequence` and `timestamp_ns`. Unknown fields, nonfinite or
oversized values and mismatched identities are rejected. The envelope is bound
to the authenticated descriptor. The result ID is deduplicated in persistent
SQLite history, including reconnects. Result text is untrusted plain text, never
HTML, commands or verified facts. It may be confidential; the archive is local
and account-private, not encrypted. No automatic deletion. Disable text at the
producer or disable Pondles with `VIBEFLOW_PONDLES=0`.

A bounded 128-item producer queue decouples model work from acknowledged IPC.
Delivery is best effort, no historical replay or remote guarantee; a full queue
or absent receiver may lose events. The first dispatch briefly waits for tray
discovery in its background thread. Native GUI notification bursts are coalesced
without dropping received archive entries. Notifications contain model metadata
only, not response text. Tray shutdown does not shut down model producers.

```python
from time import time_ns
from uuid import uuid4
from danceflow_vibeflow.moves import ensure_service
from danceflow_vibeflow.pondles import publish_pondle, flush_pondles

ensure_service(producer="Potbot")
publish_pondle(result_id=uuid4().hex, provider="fixture", model="example-reasoner",
               role="reasoning", completed_ns=time_ns(), source="hosted",
               text="Synthetic completed answer", usage={"output_tokens": 4})
flush_pondles(10)
```
