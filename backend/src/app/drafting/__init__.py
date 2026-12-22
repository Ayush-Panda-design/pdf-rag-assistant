"""Court-document drafting: templates, the facts they need, checks, and Word export.

Pure domain code (imports only app.core): no database, no model calls. The model only proposes
facts; every fact is checked against the source text here, and the wording of a document comes
from its template, never from the model.
"""
