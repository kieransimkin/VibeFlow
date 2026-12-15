# General generated-asset transport (VibeFlow 0.2.0)

The legacy `moves` bitmap protocol is unchanged. A producer can start an
independent service with `ensure_service(producer="FrameRudiments")` even when
RasterMoves is embedded in the same PID. Discovery includes the legacy numeric
registry records and named `<producer>-<PID>.json` records; each advertises an
instance ID, token and optional `capabilities` array. Authentication and the
account-private discovery directory are unchanged. Subscribe separately to
`moves` and `assets` using the existing `subscribe` event.

```python
from danceflow_vibeflow.moves import bitmap_job, publish_file, publish_bytes

@bitmap_job("generate", producer="FrameRudiments")
def generate(path):
    # Close and commit the output before sending it.
    path.write_bytes(b"asset")
    publish_file(path, producer="FrameRudiments", kind="data")
    publish_bytes(b"generated", name="example.custom", producer="FrameRudiments")
```

## Asset event schema 1

Every Socket.IO `asset` event contains `(metadata, binary_payload)`. All parts
share `asset_schema: 1`, `producer`, `pid`, `instance_id`, `asset_id`,
`sequence`, `timestamp_ns`, `job_id`, and `operation`. IDs are scoped to the
producer instance. The asset transfer has one logical sequence number.

| `part` | Additional metadata | Binary payload |
|---|---|---|
| `begin` | `name` (basename only), `size_bytes`, `media_type`, `kind`, `stage`, optional `workflow` | empty |
| `chunk` | `offset` (contiguous byte offset) | 1–4,194,304 bytes |
| `end` | `size_bytes`, `sha256` (lowercase hexadecimal) | empty |
| `abort` | none | empty |

A subscriber acknowledges each packet with `{ "ok": true }` only after
acceptance. The producer fixes the subscriber set at `begin`, so a late
subscriber never receives just a transfer suffix. Negative ACK or timeout
removes that peer; other peers may continue. The receiver writes to a unique
private staging file, verifies contiguous offsets, total length, and final
SHA-256, then commits to the archive. It drops partial files on a failed or
interrupted connection. The original basename is metadata, never an archive
path. Unknown filename extensions are stored as `.bin`. File size is limited
to 64 GiB per asset and available archive space; transfers are serialized per
producer. Original bytes are retained, not transcoded. No file or bitmap is
read/encoded in the absence of subscribers. Producers must call publication
only after generation, not for inputs or confidential scratch data.

The generated-assets browser and notifications are separate from the image
mosaic UI. Both histories survive restart. This local archive can consume
substantial disk space; there is no automatic retention or historical replay.
Start VibeFlow before generation if the earliest outputs matter. A process
crash can leave an uncommitted staging file; it is not shown in history.
No received attachment is automatically executed, decoded or opened. The
folder button exposes the local archive to the user for deliberate inspection.
