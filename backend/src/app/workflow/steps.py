"""Step definitions for checkpointed jobs.

Each step writes its output under a key of its job, attempt and step. A retried job reuses the
output of every step that finished (the database records which key that is), and a worker
that lost its job to a newer attempt can only write under its own old attempt, which nothing
reads; the storage sweep removes such leftovers.
"""

# Ingestion: read the PDF, split it into chunks, embed them. Storing the chunks is the final
# transaction of the job, not a checkpoint: it is idempotent (chunks are replaced).
EXTRACT = "extract"
CHUNK = "chunk"
EMBED = "embed"
INGEST_STEPS = (EXTRACT, CHUNK, EMBED)


def embed_part(start: int) -> str:
    """A long document is embedded in parts, each its own step, named by its first chunk."""
    return f"{EMBED}_{start:06d}"


def output_key(job_id: str, step: str, attempt: int) -> str:
    return f"jobs/{job_id}/{attempt}/{step}.json"


def job_prefix(job_id: str) -> str:
    return f"jobs/{job_id}/"
