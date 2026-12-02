"""Local adapter notes.

`Store` (SQLite) and `app.telemetry.write_telemetry_batch` (local JSONL) are the
current implementations of the protocols in `base.py`. Future adapters should
live here, for example:

- ``FirestoreSessionStore``
- ``GcsTelemetrySink``
- ``BigQueryLeadStore``
- ``FirebaseAuthProvider``
- ``BigQueryAnalyticsProvider``
- ``Neo4jGraphProvider``

Keeping these boundaries explicit lets the local MVP be replaced without
rewriting routes or templates.
"""
