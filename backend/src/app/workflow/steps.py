"""Step definitions for checkpointed jobs.

Each step writes its output under a deterministic key, so a retried job reuses the output of
every step that finished and a repeated step overwrites the same output.
"""

# Ingestion: read the PDF, split it into chunks, embed them. Storing the chunks is the final
# transaction of the job, not a checkpoint: it is idempotent (chunks are replaced).
EXTRACT = "extract"
CHUNK = "chunk"
EMBED = "embed"
INGEST_STEPS = (EXTRACT, CHUNK, EMBED)


def output_key(job_id: str, step: str) -> str:
    return f"jobs/{job_id}/{step}.json"


def job_prefix(job_id: str) -> str:
    return f"jobs/{job_id}/"
