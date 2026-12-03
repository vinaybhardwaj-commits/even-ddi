# Release notes: v1.0.0

First release of the DDI checker: one engine and one table file, run three ways: as a service (HTTP), as a container, or as a Python library and command (`ddi-check`).

**v1.0.0 is for integration and testing. Do not switch it on for live prescribing until KNOWN-ISSUES.md is empty (v1.0.1).** See [KNOWN-ISSUES.md](../KNOWN-ISSUES.md).

Table assets (GitHub Release `table-ddi-table-v1.0.5-be889b9e`), 187,660 pairs, 411 signed:

| File | Size |
|---|---|
| `ddi-table-v1.0.5-be889b9e.ddipack` | 56,647,680 bytes |
| `.ddipack.sha256` / `RELEASE.json` / `SHA256SUMS` | 157 bytes / 9,894 bytes / checksums |

Pin (`content_sha256`): `4388c6087cf14b846afa8950bd08e5a68d86121b3995a8a92f49136ae5d03ac2`. Rollback table: `ddi-table-v1.0.4-00ec364c`, with its own pin.

## Clinical decisions it implements

Decisions of the first deploying hospital's clinical lead, 3 Dec 2026.

1. **Fail closed.** If the checker is down or too slow, the prescription is held. Never "no interactions".
2. **Alert levels.** `contraindicated`: stop and type a reason. `major`: pop-up to acknowledge. `moderate`: notice. `minor`: hidden unless asked for.
3. **Oral and skin NSAID together:** a quiet notice (`same_class_topical`, level `info`).
4. **Sulfonylurea with insulin:** `moderate`.
5. **Unrecognised medicine:** a notice, not a block; the client stores that the line was unchecked.
6. **Two systemic NSAIDs:** `major`. Ketorolac paired with another NSAID: `contraindicated`.
